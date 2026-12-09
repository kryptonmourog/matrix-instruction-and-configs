"""Проверка matrix_up.sh через терминал во временной файловой системе Linux.

Запуск: GUM=/путь/к/gum python3 tests/test_panel.py -v
Для запуска нужны tmux, bubblewrap, Bash, GNU coreutils, PyYAML и Jinja2.
"""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/matrix_up.sh'
PORTS = 'Что сделать с портами?'
ADDRESSES = 'Адрес какого сервиса изменить?'
HOME = 'Что сделать?'
MAS_KEY = 'ab' * 32
ADMIN_FIXTURE = 'FixtureValue2026'
CONFIG = '''\
matrix_domain: ui.test
matrix_server_fqn_matrix: matrix.ui.test
matrix_homeserver_url: 'https://{{ matrix_server_fqn_matrix }}'
matrix_playbook_ssl_enabled: true
matrix_client_element_enabled: true
matrix_client_element_scheme: https
matrix_client_element_hostname: element.ui.test
matrix_client_element_path_prefix: /old
matrix_element_admin_enabled: false
matrix_element_admin_scheme: https
matrix_element_admin_hostname: admin.ui.test
matrix_element_admin_path_prefix: /
matrix_ketesa_enabled: true
matrix_ketesa_hostname: '{{ matrix_server_fqn_matrix }}'
matrix_ketesa_path_prefix: /admin
'''


def matches_gum_version(output, version):
    fields = output.split()
    return len(fields) >= 3 and fields[:2] == ['gum', 'version'] and fields[2] in (version, 'v' + version)


class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gum = os.environ.get('GUM') or shutil.which('gum')
        if not gum:
            raise RuntimeError('Set GUM to the gum binary pinned in matrix_up.sh')
        cls.version = next(line.split('"')[1] for line in SCRIPT.read_text().splitlines()
                           if line.startswith('GUM_VERSION='))
        installed = subprocess.check_output([gum, '--version'], text=True)
        if not matches_gum_version(installed, cls.version):
            raise RuntimeError(f'These tests require gum {cls.version}')
        # Пользователю root в пространстве имён может быть недоступен домашний каталог владельца репозитория.
        assets = tempfile.TemporaryDirectory(prefix='matrix-up-assets-')
        cls.addClassCleanup(assets.cleanup)
        cls.script = shutil.copy(SCRIPT, Path(assets.name) / 'matrix_up.sh')
        cls.gum = shutil.copy(gum, Path(assets.name) / 'gum')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='matrix-up-tui-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.socket = str(self.root / 'tmux.sock')
        self.addCleanup(self.tmux, 'kill-server', check=False)
        self.inventory = self.root / 'repo/inventory/host_vars/matrix.ui.test/vars.yml'
        self.hosts = self.root / 'repo/inventory/hosts'
        self.config = self.root / 'config'
        self.inventory.parent.mkdir(parents=True)
        self.inventory.write_text(CONFIG)
        self.profile = self.root / 'profiles/matrix-up'
        self.profile.parent.mkdir()
        self.config.mkdir()
        (self.root / 'ufw').mkdir()
        (self.root / 'docker-dropin').mkdir()
        (self.root / 'passwd').write_text('root:x:0:0:root:/root:/bin/bash\n')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.stub('ansible-playbook', 'echo "$*" >> /etc/matrix_up/ansible.calls')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def tmux(self, *args, check=True):
        result = subprocess.run(['tmux', '-S', self.socket, '-f', '/dev/null', *args],
                                capture_output=True, text=True, check=check)
        return result.stdout

    def start(self, *args, size=(120, 45), stdin_text=None):
        command = ['bwrap', '--unshare-all', '--die-with-parent', '--uid', '0', '--gid', '0',
                   '--clearenv', '--setenv', 'PATH', '/fixture-bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
                   '--setenv', 'HOME', '/root', '--setenv', 'TERM', 'xterm-256color',
                   '--setenv', 'LANG', 'C.UTF-8', '--ro-bind', '/usr', '/usr']
        for name in ('bin', 'sbin', 'lib', 'lib64'):
            path = Path('/') / name
            if path.exists():
                command += ['--ro-bind', str(path.resolve()), str(path)]
        if Path('/etc/alternatives').is_dir():
            command += ['--ro-bind', '/etc/alternatives', '/etc/alternatives']
        command += ['--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp', '--dir', '/run',
                    '--dir', '/opt', '--dir', '/var/log', '--tmpfs', '/usr/local', '--dir', '/usr/local/bin',
                    '--ro-bind', str(self.root / 'passwd'), '/etc/passwd',
                    '--bind', str(self.root / 'repo'), '/root/matrix-docker-ansible-deploy',
                    '--bind', str(self.root / 'config'), '/etc/matrix_up',
                    '--bind', str(self.root / 'ufw'), '/etc/ufw',
                    '--bind', str(self.root / 'docker-dropin'), '/etc/systemd/system/docker.service.d',
                    '--bind', str(self.profile.parent), '/etc/ufw/applications.d',
                    '--ro-bind', str(self.bin), '/fixture-bin',
                    '--ro-bind', str(self.gum), f'/usr/local/lib/matrix_up/gum-{self.version}/gum',
                    '--ro-bind', str(self.script), '/matrix_up.sh', '--chdir', '/root',
                    'bash', '/matrix_up.sh', *args]
        # Оставляем код завершения на экране после выхода Bash.
        input_pipe = "" if stdin_text is None else "printf %s " + shlex.quote(stdin_text) + " | "
        launch = "trap : INT; " + input_pipe + shlex.join(command) + '; printf "\\nEXIT=%d\\n" "$?"; exec sleep 120'
        self.tmux('new-session', '-d', '-x', str(size[0]), '-y', str(size[1]), '-s', 'panel', 'sh', '-c', launch)

    def screen(self):
        return self.tmux('capture-pane', '-p', '-t', 'panel')

    def see(self, *labels):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            screen = self.screen()
            if all(label in screen for label in labels):
                return screen
            time.sleep(.04)
        self.fail(f'Missing {labels!r} in terminal:\n{screen.rstrip()}')

    def key(self, *keys):
        self.tmux('send-keys', '-t', 'panel', *keys)

    def type_text(self, text):
        self.tmux('send-keys', '-t', 'panel', '-l', '--', text)

    def select(self, label):
        # Перед выбором проверяем, на каком пункте стоит курсор.
        for _ in range(14):
            lines = self.screen().splitlines()
            current = next((line[2:] for line in lines if line.startswith('> ')), None)
            if current == label:
                self.key('Enter')
                return
            if current is None:
                self.fail(f'No menu cursor in {lines!r}')
            self.key('Down')
            deadline = time.monotonic() + 1
            while '> ' + current in self.screen().splitlines() and time.monotonic() < deadline:
                time.sleep(.02)
        self.fail(f'Cannot select {label!r}')

    def replace_input(self, prompt, value):
        self.see(prompt, '› ')
        self.key('C-a', 'C-k')
        self.type_text(value)
        self.key('Enter')

    def ports(self):
        self.see(HOME, 'Публичные порты')
        self.select('Публичные порты')
        self.see(PORTS, '> Изменить TCP')

    def address(self, name):
        self.see(HOME, '> Обновить состояние')
        self.select('Адреса веб-интерфейсов')
        self.see(ADDRESSES, '> Ketesa')
        self.select(name)
        self.see('Домен ' + name, '› ')

    def test_small_screen_status_resize_and_refresh(self):
        self.start(size=(80, 24))
        self.see('Matrix · панель управления', HOME, '> Состояние сервера', 'Выход')
        self.select('Состояние сервера')
        self.see('Сервисы Matrix', 'https://matrix.ui.test', 'https://element.ui.test/old/')
        self.key('q')
        self.see(HOME, '> Состояние сервера')
        self.tmux('resize-window', '-t', 'panel', '-x', '120', '-y', '45')
        self.select('Состояние сервера')
        self.see('Сервисы Matrix')
        self.key('Escape')
        self.see('Matrix · панель управления', HOME, '> Обновить состояние')
        self.inventory.write_text(CONFIG.replace('element.ui.test', 'refresh.ui.test'))
        self.select('Обновить состояние')
        self.see('https://refresh.ui.test/old/', '> Обновить состояние')
        self.assertNotIn('https://element.ui.test/', self.screen())

    def test_plain_reinstall_stays_plain(self):
        (self.config / 'matrix.env').write_text(f'MAS_ENC_KEY="{MAS_KEY}"\n' + ''.join(
            f'{key}="fixture"\n' for key in ('GENERIC_SECRET', 'DB_PASSWORD', 'COTURN_SECRET')))
        self.start('--plain')
        self.see(HOME, 'Номер пункта:')
        self.key('8', 'Enter')
        self.see('=== Matrix · установка', 'IP (v4) сервера')
        self.key('C-c')
        self.see('EXIT=130')

    def prepare_reinstall(self):
        repo = self.root / 'repo'
        (repo / '.git').mkdir()
        defaults = repo / 'group_vars/matrix_servers'
        defaults.parent.mkdir()
        defaults.write_text("matrix_client_element_hostname: '{{ matrix_server_fqn_element }}'\n"
                            "matrix_client_element_path_prefix: /\nmatrix_client_element_scheme: https\n"
                            "matrix_playbook_ssl_enabled: true\n"
                            "matrix_homeserver_url: 'https://{{ matrix_server_fqn_matrix }}'\n")
        original = CONFIG.replace("'{{ matrix_server_fqn_matrix }}'", 'ketesa.ui.test') + (
            'matrix_server_fqn_element: fallback.ui.test\n'
            'your_ip: 192.0.2.3\ncoturn_hostname: turn.ui.test\nmatrix_element_call_hostname: call.ui.test\n'
            'ntfy_hostname: ntfy.ui.test\ntraefik_config_certificatesResolvers_acme_email: fixture@ui.test\n'
            'matrix_homeserver_generic_secret_key: "fixture"\ncoturn_turn_static_auth_secret: "fixture"\n'
            f'matrix_authentication_service_config_secrets_encryption: "{MAS_KEY}"\n'
            'postgres_connection_password: |-\n  test\'s "quoted" $value\\path\n')
        self.inventory.write_text(original)
        self.hosts.write_text('[matrix_servers]\nmatrix.ui.test ansible_connection=local # сохранить\n'
                              '[monitoring]\nmonitor.ui.test\n')
        # Секреты и адреса берём из inventory, как на сервере без сохранённых ответов мастера.
        (self.config / 'matrix.env').write_text('TG_BRIDGE="none"\nELEMENT_WEB_PATH_PREFIX="/legacy"\n')
        shutil.copy(SCRIPT.parents[1] / 'configs/vars.yml', self.bin / 'vars.yml')
        self.stub('curl', 'test "$3" = "-o" && cp /fixture-bin/vars.yml "$4"')
        self.stub('swapon', 'echo /swapfile')
        self.stub('git', 'case "$*" in *merge-base*) exit 1;; *checkout*) echo "$*" > /etc/matrix_up/checkout;; esac')
        for name in ('apt-get', 'add-apt-repository', 'just', 'docker'):
            self.stub(name, 'exit 0')
        self.firewall_commands()
        return original

    def run_reinstall(self):
        self.start('--install', '--plain', size=(140, 50))
        self.see('Логин админа')
        self.key('Enter')
        self.see('Пароль админа (от 12 символов')
        self.type_text(ADMIN_FIXTURE)
        self.key('Enter')
        self.see('номер — исправить')
        self.key('Enter')

    def test_reinstall_preserves_addresses_and_shows_summary(self):
        original = self.prepare_reinstall()
        hosts = self.hosts.read_bytes()
        self.run_reinstall()
        self.see('Установка завершена!', 'https://element.ui.test/', 'https://ketesa.ui.test/admin/',
                 'Админка Element Admin: не установлена', 'EXIT=0')
        saved = self.inventory.read_text()
        values = yaml.safe_load(saved)
        self.assertEqual(values['matrix_server_fqn_element'], 'fallback.ui.test')
        self.assertEqual(values['matrix_client_element_hostname'], 'element.ui.test')
        self.assertEqual(values['matrix_client_element_path_prefix'], '/old')
        self.assertEqual(values['matrix_element_admin_hostname'], 'admin.ui.test')
        self.assertNotIn('/legacy', saved)
        self.assertEqual(values['postgres_connection_password'], yaml.safe_load(original)['postgres_connection_password'])
        self.assertEqual(values['matrix_authentication_service_config_secrets_encryption'], MAS_KEY)
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertEqual(next(self.inventory.parent.glob('vars.yml.bak-*')).read_text(), original)
        pin = next(line.split('"')[1] for line in SCRIPT.read_text().splitlines() if line.startswith('PLAYBOOK_COMMIT='))
        self.assertIn('checkout -q ' + pin, (self.root / 'config/checkout').read_text())

    def test_interactive_reinstall_prefers_live_settings_to_stale_answers(self):
        self.prepare_reinstall()
        with (self.config / 'matrix.env').open('a') as f:
            f.write('DOMAIN_WEB_CLIENT="stale.ui.test"\nKETESA_ENABLED="false"\n')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        installed = yaml.safe_load(self.inventory.read_text())
        self.assertEqual(installed['matrix_client_element_hostname'], 'element.ui.test')
        self.assertIs(installed['matrix_ketesa_enabled'], True)
        self.assertNotIn('stale.ui.test', (self.config / 'matrix.env').read_text())

    def test_first_install_still_uses_template_defaults(self):
        self.prepare_reinstall()
        self.inventory.unlink()
        (self.config / 'matrix.env').write_text(
            'YOUR_IP="192.0.2.3"\nDOMAIN="ui.test"\nDOMAIN_MATRIX="matrix.ui.test"\n'
            'DOMAIN_WEB_CLIENT="web.ui.test"\nELEMENT_ADMIN_ENABLED="false"\nDOMAIN_COTURN="turn.ui.test"\nDOMAIN_CALL="call.ui.test"\n'
            'DOMAIN_NTFY="ntfy.ui.test"\nADMIN_EMAIL="fixture@ui.test"\nNEED_XRAY="no"\nTG_BRIDGE="none"\n')
        self.start('--install', '--plain', size=(140, 50), stdin_text='admin\n' + ADMIN_FIXTURE + '\n')
        self.see('Установка завершена!', 'EXIT=0')
        settings = yaml.safe_load(self.inventory.read_bytes())
        self.assertEqual(settings['matrix_server_fqn_element'], 'web.ui.test')
        self.assertEqual(settings['devture_systemd_service_manager_up_verification_delay_seconds'], 600)
        self.assertNotIn('your_proxy_http_proxy', settings)
        self.assertFalse(list(self.inventory.parent.glob('vars.yml.bak-*')))

    def test_reinstall_keeps_manual_settings_and_is_idempotent(self):
        original = self.prepare_reinstall()
        custom = """# Пакет из репозитория Debian, собственный сертификат и настройки сервисов
matrix_playbook_docker_installation_enabled: false
devture_systemd_service_manager_up_verification_delay_seconds: 7  # таймаут для этого узла
coturn_tls_key_path: &key_path /lab/tls.key
custom_key_path: *key_path
coturn_container_additional_volumes:
  - {src: /lab/tls.key, dst: /etc/turn.key, options: ro}
traefik_provider_configuration_extension_yaml: |
  tls:
    stores: {}
matrix_synapse_configuration_extension_yaml: |
  user_directory:
    enabled: false
custom_jinja: '{{ inventory_hostname }}'
encrypted_setting: !vault |
  synthetic-vault-fixture
"""
        self.inventory.write_text(original + custom)
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        installed = self.inventory.read_bytes()
        self.assertIn(custom.encode(), installed)
        self.assertEqual(next(self.inventory.parent.glob('vars.yml.bak-*')).read_text(), original + custom)
        self.tmux('kill-session', '-t', 'panel')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertEqual(self.inventory.read_bytes(), installed)
        self.assertEqual(len(list(self.inventory.parent.glob('vars.yml.bak-*'))), 1)
        self.assertEqual(list(self.inventory.parent.glob('*.yml')), [self.inventory])

    def test_reinstall_applies_new_answers_and_keeps_host_inventory(self):
        original = self.prepare_reinstall()
        sibling = self.inventory.with_name('site.yml')
        sibling.write_text('custom_site: preserved\n')
        hosts = self.hosts.read_bytes()
        env = self.config / 'matrix.env'
        with env.open('a') as f:
            f.write('DOMAIN_MATRIX="new-matrix.ui.test"\nDOMAIN_WEB_CLIENT="chat.ui.test"\n'
                    'KETESA_ENABLED="false"\nDB_PASSWORD="stale-fixture"\n')
        self.start('--install', '--plain', size=(140, 50), stdin_text='admin\n' + ADMIN_FIXTURE + '\n')
        self.see('Установка завершена!', 'EXIT=0')
        settings = yaml.safe_load(self.inventory.read_bytes())
        self.assertEqual(settings['matrix_server_fqn_matrix'], 'new-matrix.ui.test')
        self.assertEqual(settings['matrix_server_fqn_element'], 'chat.ui.test')
        self.assertEqual(settings['matrix_client_element_hostname'], 'chat.ui.test')
        self.assertIs(settings['matrix_ketesa_enabled'], False)
        self.assertEqual(settings['postgres_connection_password'], yaml.safe_load(original)['postgres_connection_password'])
        self.assertNotIn('stale-fixture', env.read_text())
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertEqual(sibling.read_text(), 'custom_site: preserved\n')
        self.assertEqual(list(self.inventory.parents[1].glob('*/vars.yml')), [self.inventory])

    def test_disabling_xray_keeps_unrelated_docker_arguments(self):
        self.prepare_reinstall()
        with self.inventory.open('a') as f:
            f.write("""your_proxy_http_proxy: http://proxy.ui.test
your_proxy_no_proxy: localhost
matrix_synapse_container_extra_arguments:
  - --env
  - KEEP=1
  - --env
  - http_proxy={{ your_proxy_http_proxy }}
  - --dns
  - 127.0.0.11
  - --cap-drop=ALL
ntfy_container_extra_arguments: ["--env", "https_proxy={{ your_proxy_http_proxy }}"]
""")
        with (self.config / 'matrix.env').open('a') as f:
            f.write('NEED_XRAY="no"\n')
        self.start('--install', '--plain', size=(140, 50), stdin_text='admin\n' + ADMIN_FIXTURE + '\n')
        self.see('Установка завершена!', 'EXIT=0')
        settings = yaml.safe_load(self.inventory.read_bytes())
        self.assertEqual(settings['matrix_synapse_container_extra_arguments'], ['--env', 'KEEP=1', '--cap-drop=ALL'])
        for key in ('your_proxy_http_proxy', 'your_proxy_no_proxy', 'ntfy_container_extra_arguments'):
            self.assertNotIn(key, settings)

    def test_reinstall_edits_flow_mapping_without_losing_comments(self):
        old = yaml.safe_load(self.prepare_reinstall())
        old.update({'your_proxy_http_proxy': 'http://proxy.ui.test', 'your_proxy_no_proxy': 'localhost',
                    'custom_list': [1, False, 'third']})
        self.inventory.write_text(yaml.safe_dump(old, default_flow_style=True, width=10000).rstrip() +
                                  '  # настройки этого сервера\n')
        with (self.config / 'matrix.env').open('a') as f:
            f.write('NEED_XRAY="no"\n')
        self.start('--install', '--plain', size=(140, 50), stdin_text='admin\n' + ADMIN_FIXTURE + '\n')
        self.see('Установка завершена!', 'EXIT=0')
        installed = self.inventory.read_text()
        self.assertIn('# настройки этого сервера', installed)
        self.assertNotIn('your_proxy_', installed)
        self.assertEqual(yaml.safe_load(installed)['custom_list'], old['custom_list'])

    def test_configured_vault_secret_keeps_its_original_tag(self):
        old = self.prepare_reinstall().split('postgres_connection_password:')[0]
        vault = 'postgres_connection_password: !vault |\n  synthetic-vault-fixture\n'
        self.inventory.write_text(old + vault)
        with (self.config / 'matrix.env').open('a') as f:
            f.write('DB_PASSWORD="unattended-fixture"\n')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertIn(vault, self.inventory.read_text())
        self.assertNotIn('unattended-fixture', self.inventory.read_text())

    def test_reinstall_rejects_duplicate_manual_keys_before_publish(self):
        old = self.prepare_reinstall() + 'custom_scalar: first\ncustom_scalar: second\n'
        self.inventory.write_text(old)
        hosts = self.hosts.read_bytes()
        self.run_reinstall()
        self.see('повторяющиеся', 'EXIT=1')
        self.assertEqual(self.inventory.read_text(), old)
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def test_failed_template_download_preserves_inventory(self):
        original = self.prepare_reinstall()
        hosts = self.hosts.read_bytes() + b'[telegram_bridge_servers]\nbridge ansible_host=bridge.ui.test\n'
        self.hosts.write_bytes(hosts)
        self.stub('curl', 'exit 22')
        self.run_reinstall()
        self.see('не удалось скачать', 'EXIT=1')
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertEqual(self.inventory.read_text(), original)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def test_concurrent_reinstall_edit_keeps_live_inventory(self):
        old = self.prepare_reinstall()
        hosts = self.hosts.read_bytes()
        self.stub('git', """case "$*" in *merge-base*) exit 1;; *checkout*)
    printf 'manual_change: keep\\n' >> /root/matrix-docker-ansible-deploy/inventory/host_vars/matrix.ui.test/vars.yml;;
esac""")
        self.run_reinstall()
        self.see('изменился во время подготовки', 'EXIT=1')
        self.assertEqual(self.inventory.read_text(), old + 'manual_change: keep\n')
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def test_incomplete_template_preserves_both_files(self):
        original = self.prepare_reinstall()
        hosts = self.hosts.read_bytes()
        (self.bin / 'vars.yml').write_text('matrix_domain: ui.test\n')
        self.run_reinstall()
        self.see('Шаблон не сохранил обязательные параметры', 'EXIT=1')
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertEqual(self.inventory.read_text(), original)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def prepare_remote_reinstall(self):
        self.prepare_reinstall()
        with self.inventory.open('a') as f:
            f.write('telegram_bridge_language: en\ntelegram_bridge_image: local/testing:custom\n')
        hosts = self.hosts.read_bytes() + (
            '[telegram_bridge_servers] # своя группа\n'
            'eu ansible_host=bridge.ui.test ansible_port=2222 my_setting=yes\n'
            '[extra:vars] # сохранить переменные группы\nmonitor=true\n'
        ).encode()
        self.hosts.write_bytes(hosts)
        (self.config / 'matrix.env').write_text('TG_BRIDGE="remote"\nTG_API_ID="12345"\n'
                                               'TG_API_HASH="' + 'a' * 32 + '"\n'
                                               'TG_ENCRYPTION="false"\nTG_DIRECT_MEDIA="false"\n')
        (self.root / 'repo/telegram-advanced/.git').mkdir(parents=True)
        self.stub('ssh-keygen', 'exit 0')
        self.stub('ssh', 'echo new')
        self.stub('ansible-playbook', '''echo "$*" >> /etc/matrix_up/ansible.calls
case "$*" in *telegram-advanced/site.yml*)
    mkdir -p /opt/matrix-telegram-wsproxy
    echo fixture > /opt/matrix-telegram-wsproxy/registration.yaml;;
esac''')
        return hosts

    def test_remote_reinstall_keeps_custom_inventory(self):
        hosts = self.prepare_remote_reinstall()
        self.stub('apt-get', '''case "$*" in *docker-compose*) exit 1;; esac''')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertEqual(self.hosts.read_bytes(), hosts)
        self.assertIn('telegram-advanced/site.yml', (self.config / 'ansible.calls').read_text())
        settings = yaml.safe_load(self.inventory.read_bytes())
        self.assertEqual(settings['telegram_api_id'], 12345)
        self.assertEqual(settings['telegram_bridge_language'], 'en')
        self.assertEqual(settings['telegram_bridge_image'], 'local/testing:custom')

    def mock_missing_compose(self, engine, package):
        self.prepare_remote_reinstall()
        self.stub('docker', '''if [ "$*" = "compose version" ]; then
    test -f /etc/matrix_up/compose-installed
fi''')
        self.stub('dpkg-query', f'''if [ "$3" = "{engine}" ]; then printf 'install ok installed'; else exit 1; fi''')
        self.stub('apt-get', f'''case "$*" in
    *docker-compose*) test "$*" = "-o DPkg::Lock::Timeout=300 install -y --no-remove {package}" && touch /etc/matrix_up/compose-installed;;
esac''')

    def test_reinstall_waits_for_dpkg_during_package_changes(self):
        self.prepare_reinstall()
        self.stub('apt-get', '''case " $* " in
    *" install "*|*" upgrade "*)
        test "$1 $2" = "-o DPkg::Lock::Timeout=300" || exit 100
        echo "$*" >> /etc/matrix_up/package-changes;;
esac''')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        calls = (self.config / 'package-changes').read_text()
        self.assertIn('upgrade -y', calls)
        self.assertIn('install -y ansible', calls)

    def test_remote_bridge_installs_ubuntu_compose(self):
        self.mock_missing_compose('docker.io', 'docker-compose-v2')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertTrue((self.config / 'compose-installed').exists())

    def test_existing_ansible_core_is_upgraded_with_the_collections(self):
        self.prepare_remote_reinstall()
        self.stub('apt-get', '''case " $* " in
    *" install -y ansible ansible-core "*) touch /etc/matrix_up/core-upgraded;;
esac''')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertTrue((self.config / 'core-upgraded').exists())

    def test_remote_bridge_installs_docker_ce_compose(self):
        self.mock_missing_compose('docker-ce-cli', 'docker-compose-plugin')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertTrue((self.config / 'compose-installed').exists())

    def test_remote_bridge_checks_compose_before_running_playbook(self):
        self.mock_missing_compose('docker.io', 'docker-compose-v2')
        self.stub('apt-get', 'exit 0')
        self.run_reinstall()
        self.see('не удалось установить Docker Compose', 'EXIT=1')
        self.assertNotIn('telegram-advanced/site.yml', (self.config / 'ansible.calls').read_text())

    def test_remote_bridge_with_unmanaged_docker_and_missing_compose(self):
        self.mock_missing_compose('unmanaged', '')
        self.run_reinstall()
        self.see('Установите плагин для своего Docker', 'EXIT=1')
        self.assertFalse((self.config / 'compose-installed').exists())
        self.assertNotIn('telegram-advanced/site.yml', (self.config / 'ansible.calls').read_text())

    def test_unreadable_secret_stops_reinstall(self):
        self.prepare_reinstall()
        original = self.inventory.read_text().split('postgres_connection_password:')[0] + (
            'postgres_connection_password: !vault |\n  opaque-test-data\n')
        self.inventory.write_text(original)
        (self.config / 'matrix.env').write_text('')
        self.start('--install', '--plain')
        self.see('значение DB_PASSWORD не найдено', 'EXIT=1')
        self.assertNotIn('DB_PASSWORD=', (self.config / 'matrix.env').read_text())
        self.assertEqual(self.inventory.read_text(), original)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def test_registration_password_passed_privately(self):
        self.prepare_reinstall()
        self.stub('python3', f'''for arg do
    if [ "$arg" = "{ADMIN_FIXTURE}" ]; then touch /etc/matrix_up/password-in-argv; fi
done
exec /usr/bin/python3 "$@"''')
        self.stub('ansible-playbook', f'''case "$*" in *--tags=register-user*)
    for arg do
        case "$arg" in @*) file=${{arg#@}};; esac
    done
    /usr/bin/python3 - "$file" <<'PY' || exit 1
import json, stat, sys
from pathlib import Path
path = Path(sys.argv[1])
expected = dict(username="admin", password="{ADMIN_FIXTURE}", admin="yes")
if json.loads(path.read_text()) != expected or stat.S_IMODE(path.stat().st_mode) != 0o600:
    sys.exit(1)
PY
    touch /etc/matrix_up/registration-ok
esac''')
        self.run_reinstall()
        self.see('Установка завершена!', 'EXIT=0')
        self.assertTrue((self.config / 'registration-ok').exists())
        self.assertFalse((self.config / 'password-in-argv').exists())

    def test_uninstall_local_bridge_keeps_double_puppeting(self):
        self.inventory.write_text(CONFIG + '# >>> matrix-up: мост Telegram\n'
                                  'matrix_bridge_mautrix_telegram_enabled: true\n'
                                  'matrix_appservice_double_puppet_enabled: true\n'
                                  '# <<< matrix-up: мост Telegram\n')
        self.start()
        self.see(HOME, '> Обновить состояние')
        self.select('Удалить мост Telegram')
        self.see('Удалить мост Telegram с этого сервера?', '> Нет')
        self.select('Да')
        self.see('Удалить и данные моста', '> Нет')
        self.select('Нет')
        self.see(HOME, 'Мост Telegram удалён')
        saved = yaml.safe_load(self.inventory.read_text())
        self.assertIs(saved['matrix_appservice_double_puppet_enabled'], True)
        self.assertFalse(saved.get('matrix_bridge_mautrix_telegram_enabled'))
        self.assertIn('--tags=setup-all,start', (self.config / 'ansible.calls').read_text())

    def test_enabling_admin_rechecks_saved_address(self):
        original = CONFIG.replace('path_prefix: /old', 'path_prefix: /').replace('admin.ui.test', 'element.ui.test')
        self.inventory.write_text(original)
        self.start()
        self.see(HOME, '> Обновить состояние')
        self.select('Установить админку Element Admin')
        self.see(HOME, 'уже использует другой веб-интерфейс')
        self.assertEqual(self.inventory.read_text(), original)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def test_enabling_admin_checks_entered_address(self):
        original = CONFIG.replace('matrix_element_admin_hostname: admin.ui.test\n', '').replace(
            'path_prefix: /old', 'path_prefix: /')
        self.inventory.write_text(original)
        self.start()
        self.see(HOME, '> Обновить состояние')
        self.select('Установить админку Element Admin')
        self.replace_input('Поддомен для Element Admin', 'element.ui.test')
        self.see(HOME, 'уже использует другой веб-интерфейс')
        self.assertEqual(self.inventory.read_text(), original)
        self.assertFalse((self.config / 'ansible.calls').exists())

    def test_move_element_preserves_other_service_domains(self):
        defaults = self.root / 'repo/group_vars/matrix_servers'
        defaults.parent.mkdir()
        defaults.write_text('matrix_client_element_hostname: "{{ matrix_server_fqn_element }}"\n'
                            'matrix_element_admin_hostname: "admin.{{ matrix_server_fqn_element }}"\n'
                            'matrix_element_call_hostname: "call.{{ matrix_server_fqn_element }}"\n')
        original = CONFIG.replace('matrix_client_element_hostname: element.ui.test',
                                  'matrix_server_fqn_element: element.ui.test')
        self.inventory.write_text(original.replace('matrix_element_admin_hostname: admin.ui.test\n', ''))
        self.start()
        self.address('Element Web')
        self.replace_input('Домен Element Web', 'chat.ui.test')
        self.see('https://chat.ui.test/', '> Нет')
        self.select('Да')
        self.see(HOME, 'Адрес Element Web применён')
        values = yaml.safe_load(self.inventory.read_text())
        self.assertEqual(values['matrix_server_fqn_element'], 'chat.ui.test')
        self.assertEqual(values['matrix_element_admin_hostname'], 'admin.element.ui.test')
        self.assertEqual(values['matrix_element_call_hostname'], 'call.element.ui.test')

    def test_update_selects_latest_compatible_stable_tag(self):
        tag = next(line.split('"')[1] for line in SCRIPT.read_text().splitlines() if line.startswith('RELEASE_TAG='))
        major, minor, patch = map(int, tag[1:].split('.'))
        latest = f'v{major}.{minor}.{patch + 10}'
        tags = [latest, f'v{major + 1}.0.0', f'v{major}.{minor}.{patch + 1}', latest + '-rc1', tag]
        self.stub('git', "printf 'fixture refs/tags/%s\\n' " + ' '.join(tags))
        self.stub('curl', 'echo "$2" > /etc/matrix_up/requested-url; exit 22')
        (self.root / 'repo/.git').mkdir()
        for name in ('docker', 'just'):
            self.stub(name, 'exit 0')
        self.start('--update', '--plain')
        self.see('Обновление завершено!', 'EXIT=0')
        self.assertTrue((self.config / 'requested-url').read_text().strip().endswith(f'/{latest}/scripts/matrix_up.sh'))

    def test_ufw_error_restores_profile_and_active_rules(self):
        self.firewall_commands()
        profile = '[Matrix-Public]\nports=80,443/tcp\n'
        self.profile.write_text(profile)
        rules = self.config / 'docker-firewall.nft'
        rules.write_text('original nft rules\n')
        user_rules = self.root / 'ufw/user.rules'
        user_rules.write_text('original ufw rules\n')
        self.stub('ufw', '''case "$*" in
    status) echo 'Status: active';;
    allow*) echo changed > /etc/ufw/user.rules;;
    'app update Matrix-Public') exit 24;;
    reload) cp /etc/ufw/user.rules /etc/matrix_up/ufw-live;;
esac''')
        self.start()
        self.ports()
        self.select('Изменить TCP')
        self.replace_input('TCP:', '443')
        self.see('Черновик', '> Изменить TCP')
        self.select('Применить')
        self.see('EXIT=24')
        self.assertEqual(self.profile.read_text(), profile)
        self.assertEqual(user_rules.read_text(), 'original ufw rules\n')
        self.assertEqual((self.config / 'ufw-live').read_text(), user_rules.read_text())
        self.assertEqual(rules.read_text(), 'original nft rules\n')
        self.assertFalse(any(c.startswith('-f ') for c in (self.config / 'nft.calls').read_text().splitlines()))

    def test_nft_error_restores_first_install_and_can_retry(self):
        self.firewall_commands()
        self.stub('nft', 'case "$1" in -f) exit 25;; esac')
        self.start('--firewall')
        self.see('EXIT=25')
        self.assertFalse(self.profile.exists())
        self.assertFalse((self.config / 'docker-firewall.nft').exists())
        self.assertFalse((self.root / 'docker-dropin/matrix-up-firewall.conf').exists())
        self.assertIn('--force disable', (self.config / 'ufw.calls').read_text().splitlines())
        self.tmux('kill-server')
        self.firewall_commands()
        self.start('--firewall')
        self.see('EXIT=0')
        self.assertTrue(self.profile.exists())
        self.assertTrue((self.config / 'docker-firewall.nft').exists())
        self.assertEqual((self.config / 'nft.calls').read_text().splitlines()[-1], '-f /etc/matrix_up/docker-firewall.nft')

    def test_ketesa_validation_and_back_from_preview(self):
        self.start()
        self.address('Ketesa')
        self.replace_input('Домен Ketesa', 'invalid')
        self.see('Введите доменное имя', 'Домен Ketesa')
        self.replace_input('Домен Ketesa', 'control.ui.test')
        self.replace_input('Путь Ketesa', '/../bad')
        self.see('Введите путь вида', 'Путь Ketesa')
        self.replace_input('Путь Ketesa', '/new/')
        self.see('https://control.ui.test/new/', '> Нет')
        self.select('← Назад')
        self.see('Путь Ketesa', '› /new')
        self.replace_input('Путь Ketesa', '/corrected')
        self.see('https://control.ui.test/corrected/', '> Нет')
        self.key('Escape')
        self.see('Путь Ketesa', '› /corrected')
        self.assertEqual(self.inventory.read_text(), CONFIG)

    def test_duplicate_address_rejected(self):
        self.start()
        self.address('Element Admin')
        self.replace_input('Домен Element Admin', 'element.ui.test')
        # В старой установке Element Web занимает вложенный путь, поэтому корень домена свободен.
        self.see('https://element.ui.test/', '> Нет')
        self.select('Нет')
        self.inventory.write_text(CONFIG.replace('path_prefix: /old', 'path_prefix: /'))
        self.address('Element Admin')
        self.replace_input('Домен Element Admin', 'element.ui.test')
        self.see('уже использует другой веб-интерфейс', 'https://element.ui.test/')
        self.assertFalse((self.root / 'config/ansible.calls').exists())

    def test_concurrent_address_edit_kept(self):
        self.start()
        self.address('Element Web')
        self.replace_input('Домен Element Web', 'other.ui.test')
        self.see('https://other.ui.test/', '> Нет')
        newer = CONFIG + '# одновременная правка\n'
        self.inventory.write_text(newer)
        self.select('Да')
        self.see('vars.yml изменился во время редактирования', 'EXIT=1')
        self.assertEqual(self.inventory.read_text(), newer)
        self.assertFalse((self.root / 'config/ansible.calls').exists())

    def test_log_and_escape(self):
        self.start()
        for _ in range(2):
            self.see(HOME, '> Обновить состояние')
            self.select('Журнал последней установки')
            self.see('matrix_up.sh v')
            self.key('q')
        self.see(HOME, '> Обновить состояние')
        self.key('Escape')
        self.see('EXIT=0')

    def test_remote_bridge_status_and_cancel(self):
        hosts = self.root / 'repo/inventory/hosts'
        hosts.write_text('[telegram_bridge_servers]\nbridge ansible_host=bridge.ui.test\n')
        self.start()
        self.see(HOME, 'на отдельном сервере bridge.ui.test', 'Удалить мост Telegram')
        self.select('Удалить мост Telegram')
        self.see('Удалить мост Telegram с bridge.ui.test', '> Нет')
        self.select('Нет')
        self.see(HOME, '> Обновить состояние')
        self.assertIn('bridge.ui.test', hosts.read_text())

    def firewall_commands(self):
        # Записываем вызовы команд. На тестовой ВМ правила применяют настоящие UFW и nft.
        self.stub('ip', 'case "$*" in "-4 route show default") echo "default dev eth0";; esac')
        self.stub('systemctl', 'case "$1" in is-active) exit 3;; esac')
        self.stub('ufw', 'echo "$*" >> /etc/matrix_up/ufw.calls\n'
                         'case "$1" in status) echo "Status: inactive";; esac')
        self.stub('nft', 'echo "$*" >> /etc/matrix_up/nft.calls')

    def test_firewall_apply_and_reopen(self):
        self.firewall_commands()
        self.start()
        self.ports()
        self.select('Изменить TCP')
        self.replace_input('TCP:', '443,5000-5010')
        self.see(PORTS, 'Черновик', '443,5000:5010')
        self.select('Изменить UDP')
        self.replace_input('UDP:', '3478')
        self.see(PORTS, 'UDP  3478')
        self.select('Применить')
        self.see(HOME, 'Профиль Matrix-Public применён')
        self.assertIn('ports=443,5000:5010/tcp|3478/udp', self.profile.read_text())
        config = self.root / 'config'
        rules = (config / 'docker-firewall.nft').read_text()
        self.assertIn('tcp ct original proto-dst { 443, 5000-5010 }', rules)
        self.assertIn('udp ct original proto-dst { 3478 }', rules)
        self.assertIn('counter drop', rules)
        self.assertIn('app update Matrix-Public', (config / 'ufw.calls').read_text())
        nft_calls = (config / 'nft.calls').read_text().splitlines()
        self.assertEqual(len(nft_calls), 2)
        self.assertRegex(nft_calls[0], r'^--check -f /tmp/[^ ]+/docker-firewall\.nft$')
        self.assertEqual(nft_calls[1], '-f /etc/matrix_up/docker-firewall.nft')
        self.ports()
        self.see('Сохранённый профиль', '443,5000:5010', 'UDP  3478')
        self.key('Escape')
        self.see(HOME, '> Обновить состояние')

    def test_long_port_list_in_narrow_terminal(self):
        groups = [','.join(str(p) for p in range(a, b)) for a, b in ((50001, 50013), (50013, 50021))]
        self.profile.write_text('[Matrix-Public]\nports=' + '/tcp|'.join(groups) + '/tcp|53/udp\n')
        self.start(size=(60, 24))
        self.ports()
        screen = self.see('Публичные порты', '50001', '50020', 'UDP: 53')
        self.assertNotIn('─' * 60, screen)

    def test_invalid_saved_profile(self):
        self.profile.write_text('[Matrix-Public]\nports=65536/tcp\n')
        self.start()
        self.see(HOME, '> Обновить состояние')
        self.select('Публичные порты')
        self.see(HOME, 'Некорректный диапазон или порт: 65536')
        self.assertEqual(self.profile.read_text(), '[Matrix-Public]\nports=65536/tcp\n')

    def test_cached_gum_accepts_both_exact_version_formats(self):
        shutil.copy(self.gum, self.bin / 'real-gum')
        for prefix in ('', 'v'):
            with self.subTest(prefix=prefix):
                message = f'gum version {prefix}{self.version} (fixture)'
                self.assertTrue(matches_gum_version(message, self.version))
                self.assertFalse(matches_gum_version(message, self.version + '0'))
                self.stub('cached-gum', f'if [ "$1" = --version ]; then echo "{message}"; exit; fi\n'
                                        'exec /fixture-bin/real-gum "$@"')
                self.gum = self.bin / 'cached-gum'
                self.start()
                self.see(HOME, '> Обновить состояние')
                self.key('Escape')
                self.see('EXIT=0')
                self.tmux('kill-server')

    def test_ctrl_c_main_menu(self):
        self.start()
        self.see(HOME, '> Обновить состояние')
        self.key('C-c')
        self.see('EXIT=130')

    def test_ports_validate_discard_reopen(self):
        self.start(size=(80, 24))
        self.ports()
        self.select('Изменить UDP')
        self.replace_input('UDP:', '65536')
        self.see(PORTS, 'Некорректный диапазон')
        self.select('Изменить TCP')
        self.replace_input('TCP:', '443,5000-5010')
        self.see(PORTS, '443,5000:5010', 'Черновик')
        self.select('Изменить UDP')
        self.replace_input('UDP:', '-')
        self.see(PORTS, 'UDP  -')
        self.select('Изменить TCP')
        self.replace_input('TCP:', '-')
        self.see(PORTS, 'хотя бы один порт')
        self.select('Назад')
        self.ports()
        self.see('80,443,3478', '30000:30020')
        self.assertFalse(self.profile.exists())
        self.key('Escape')
        self.see(HOME, '> Состояние сервера')
        self.select('Выход')
        self.see('EXIT=0')

    def test_enabled_address_preview_and_apply(self):
        self.start()
        self.address('Element Web')
        self.replace_input('Домен Element Web', 'CHAT.UI.TEST.')
        self.see('Текущий путь Element Web', '/old', 'https://chat.ui.test/', '> Нет')
        self.select('Нет')
        self.see(HOME, 'https://element.ui.test/old/')
        self.assertEqual(self.inventory.read_text(), CONFIG)
        self.address('Element Web')
        self.replace_input('Домен Element Web', 'chat.ui.test')
        self.see('https://chat.ui.test/', '> Нет')
        self.select('Да')
        self.see(HOME, 'Адрес Element Web применён: https://chat.ui.test/')
        self.assertEqual(next(self.inventory.parent.glob('vars.yml.bak-*')).read_text(), CONFIG)
        values = yaml.safe_load(self.inventory.read_text())
        self.assertEqual(values['matrix_client_element_hostname'], 'chat.ui.test')
        self.assertEqual(values['matrix_server_fqn_element'], 'chat.ui.test')
        self.assertEqual(values['matrix_client_element_path_prefix'], '/')
        self.assertIn('DOMAIN_WEB_CLIENT="chat.ui.test"', (self.root / 'config/matrix.env').read_text())
        self.assertIn('--tags=install-all,start', (self.root / 'config/ansible.calls').read_text())

    def test_disabled_address_saved_then_enabled(self):
        self.start()
        self.address('Element Admin')
        self.replace_input('Домен Element Admin', 'control.ui.test')
        self.see('Element Admin выключен', 'https://control.ui.test/', '> Нет')
        self.select('Да')
        self.see(HOME, 'сохранён для следующего включения', 'не установлена')
        self.assertFalse((self.root / 'config/ansible.calls').exists())
        self.select('Установить админку Element Admin')
        self.see('Плейбук применит изменения', '> Да')
        self.select('Да')
        self.see(HOME, 'Удалить админку Element Admin', 'https://control.ui.test/')
        self.assertIn('--tags=setup-all,start', (self.root / 'config/ansible.calls').read_text())

    def test_address_back_one_level(self):
        self.start()
        self.address('Ketesa')
        self.replace_input('Домен Ketesa', 'admin2.ui.test')
        self.see('Путь Ketesa', '› ')
        self.key('Escape')
        self.see('Домен Ketesa', '› admin2.ui.test')
        self.key('Escape')
        self.see(ADDRESSES, '> Ketesa')
        self.key('Escape')
        self.see(HOME, '> Обновить состояние')
        self.assertEqual(self.inventory.read_text(), CONFIG)

    def test_plain_menu_after_invalid_number(self):
        self.start('--plain')
        self.see(HOME, 'Номер пункта:')
        self.key('9', '9', 'Enter')
        self.see('Нет такого пункта.')
        self.key('3', 'Enter')
        self.see(PORTS, 'Изменить TCP')
        self.key('4', 'Enter')
        self.see(HOME, 'Номер пункта:')
        self.key('1', '0', 'Enter')
        self.see('EXIT=0')

    def test_bridge_first_question_back(self):
        self.start()
        self.see(HOME, '> Обновить состояние')
        self.select('Установить мост Telegram')
        self.see('На отдельном сервере', '← Назад')
        self.select('← Назад')
        self.see(HOME, '> Обновить состояние')


if __name__ == '__main__':
    unittest.main()
