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


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/matrix_up.sh'
PORTS = 'Что сделать с портами?'
ADDRESSES = 'Адрес какого сервиса изменить?'
HOME = 'Что сделать?'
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


class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gum = os.environ.get('GUM') or shutil.which('gum')
        if not gum:
            raise RuntimeError('Set GUM to the gum binary pinned in matrix_up.sh')
        cls.version = next(line.split('"')[1] for line in SCRIPT.read_text().splitlines()
                           if line.startswith('GUM_VERSION='))
        installed = subprocess.check_output([gum, '--version'], text=True).split()
        if 'v' + cls.version not in installed:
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
        self.inventory.parent.mkdir(parents=True)
        self.inventory.write_text(CONFIG)
        self.profile = self.root / 'profiles/matrix-up'
        self.profile.parent.mkdir()
        (self.root / 'config').mkdir()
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

    def start(self, *args, size=(120, 45)):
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
                    '--bind', str(self.profile.parent), '/etc/ufw/applications.d',
                    '--ro-bind', str(self.bin), '/fixture-bin',
                    '--ro-bind', str(self.gum), f'/usr/local/lib/matrix_up/gum-{self.version}/gum',
                    '--ro-bind', str(self.script), '/matrix_up.sh', '--chdir', '/root',
                    'bash', '/matrix_up.sh', *args]
        # Оставляем код завершения на экране после выхода Bash.
        launch = "trap : INT; " + shlex.join(command) + '; printf "\\nEXIT=%d\\n" "$?"; exec sleep 120'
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
        (self.root / 'config/matrix.env').write_text(''.join(
            f'{key}="fixture"\n' for key in ('GENERIC_SECRET', 'DB_PASSWORD', 'COTURN_SECRET', 'MAS_ENC_KEY')))
        self.start('--plain')
        self.see(HOME, 'Номер пункта:')
        self.key('8', 'Enter')
        self.see('=== Matrix · установка', 'IP (v4) сервера')
        self.key('C-c')
        self.see('EXIT=130')

    def test_reinstall_preserves_addresses_and_shows_summary(self):
        repo = self.root / 'repo'
        (repo / '.git').mkdir()
        defaults = repo / 'group_vars/matrix_servers'
        defaults.parent.mkdir()
        defaults.write_text("matrix_client_element_hostname: '{{ matrix_server_fqn_element }}'\n"
                            "matrix_client_element_path_prefix: /\nmatrix_client_element_scheme: https\n"
                            "matrix_playbook_ssl_enabled: true\n"
                            "matrix_homeserver_url: 'https://{{ matrix_server_fqn_matrix }}'\n")
        original = CONFIG.replace("'{{ matrix_server_fqn_matrix }}'", 'ketesa.ui.test') + (
            'matrix_server_fqn_element: fallback.ui.test\n')
        self.inventory.write_text(original)
        # Восстанавливаем адреса из inventory. Старый ответ мастера о пути Element пропускаем.
        answers = {'YOUR_IP': '192.0.2.3', 'DOMAIN_COTURN': 'turn.ui.test', 'DOMAIN_CALL': 'call.ui.test',
                   'DOMAIN_NTFY': 'ntfy.ui.test', 'ADMIN_EMAIL': 'fixture@ui.test', 'TG_BRIDGE': 'none',
                   'ELEMENT_WEB_PATH_PREFIX': '/legacy'}
        for key in ('GENERIC_SECRET', 'DB_PASSWORD', 'COTURN_SECRET', 'MAS_ENC_KEY'):
            answers[key] = 'fixture'
        (self.root / 'config/matrix.env').write_text(''.join(f'{k}="{v}"\n' for k, v in answers.items()))
        shutil.copy(SCRIPT.parents[1] / 'configs/vars.yml', self.bin / 'vars.yml')
        self.stub('curl', 'test "$3" = "-o" && cp /fixture-bin/vars.yml "$4"')
        self.stub('swapon', 'echo /swapfile')
        self.stub('git', 'case "$*" in *merge-base*) exit 1;; *checkout*) echo "$*" > /etc/matrix_up/checkout;; esac')
        for name in ('apt-get', 'add-apt-repository', 'just', 'docker'):
            self.stub(name, 'exit 0')
        self.firewall_commands()
        self.start('--install', '--plain', size=(140, 50))
        self.see('Логин админа')
        self.key('Enter')
        self.see('Пароль админа (от 12 символов')
        self.type_text('FixtureValue2026')
        self.key('Enter')
        self.see('номер — исправить')
        self.key('Enter')
        self.see('Установка завершена!', 'https://element.ui.test/', 'https://ketesa.ui.test/admin/',
                 'Админка Element Admin: не установлена', 'EXIT=0')
        saved = self.inventory.read_text()
        self.assertIn('matrix_server_fqn_element: "element.ui.test"', saved)
        self.assertIn('matrix_element_admin_hostname: "admin.ui.test"', saved)
        self.assertNotIn('/legacy', saved)
        self.assertEqual(next(self.inventory.parent.glob('vars.yml.bak-*')).read_text(), original)
        pin = next(line.split('"')[1] for line in SCRIPT.read_text().splitlines() if line.startswith('PLAYBOOK_COMMIT='))
        self.assertIn('checkout -q ' + pin, (self.root / 'config/checkout').read_text())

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
        for name in ('ufw', 'nft'):
            self.stub(name, f'echo "$*" >> /etc/matrix_up/{name}.calls')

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
        self.assertIn('-f /etc/matrix_up/docker-firewall.nft', (config / 'nft.calls').read_text())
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
