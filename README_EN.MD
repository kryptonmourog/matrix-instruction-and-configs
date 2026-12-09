# A Matrix server with Element and a Telegram bridge

[Русский](README.md) · **English**

`matrix-up` installs a Matrix homeserver (Synapse), the Element web client, calls and push notifications on Ubuntu. After installation, the same command opens a terminal control panel where you can update the server, add admin interfaces and connect Telegram. The services run in Docker using the [matrix-docker-ansible-deploy playbook](https://github.com/spantaleev/matrix-docker-ansible-deploy).

## Install on the Matrix server

1. **Prepare the server and DNS.** You need Ubuntu with `sudo` access, a public IP address and a domain. For a user ID such as `@anna:example.org`, the base domain is `example.org`. Point it and the subdomains you choose to the Matrix server's IP address.

   | Service | Default address for `example.org` |
   |---|---|
   | Matrix homeserver and Element Web | `mat.example.org`, `elem.example.org` |
   | Calls via Coturn and Element Call | `turn.example.org`, `call.example.org` |
   | Push notifications via ntfy | `ntfy.example.org` |
   | Element Admin and Telegram direct media | `admin.example.org` and `tm.example.org`, each needed only if you enable that feature |

2. **Download and run the installer** in a terminal on the Matrix server. On a fresh installation it upgrades system packages, creates a 4 GiB swap file if one is missing, installs Docker and Ansible, and enables UFW with rules for SSH and the Matrix services.

   ```bash
   curl -fL -o matrix_up.sh https://raw.githubusercontent.com/kryptonmourog/matrix-instruction-and-configs/refs/tags/v1.4.0/scripts/matrix_up.sh && sudo bash matrix_up.sh
   ```

3. **Choose your settings.** The prompts are in Russian. The installer suggests subdomains and asks for a Let's Encrypt contact email and a Matrix admin account. Press Enter at the password prompt to generate a password. Both admin interfaces are optional and can run together. By default, Ketesa opens at `/synapse-admin/` on the Matrix homeserver domain. Element Admin opens on its own subdomain. If you need Xray for outbound connections, have a `vless://` link ready. You can add Telegram later.

4. **Review the settings and sign in to Element.** You can edit any field on the review screen before installation starts. Press Esc during setup to go back one question. For plain text, add `--plain` and enter `<` to go back. Once installation finishes, the script prints the Element Web address and the credentials for the admin account it created.

## Public ports

The installer uses the `Matrix-Public` UFW profile for inbound connections to the host. An nftables rule uses the same list for new connections from public interfaces to Docker bridges, including IPv6. For a port mapping, the rule checks the published host port. SSH gets a separate UFW rule for its detected listening port.

| Service | TCP | UDP |
|---|---|---|
| Web and Matrix federation | 80, 443, 8448 | 443, 8448 |
| Coturn | 3478, 5349 | 3478, 5349, 49152–49652 |
| LiveKit for Element Call | 5350, 7881 | 3479, 7882, 30000–30020 |

Open **Публичные порты** (Public ports) in `sudo matrix-up` to see the saved TCP and UDP lists, or the defaults on first use. Choose **Изменить TCP** or **Изменить UDP** to edit a list. Separate ports with commas, enter ranges as `30000:30020`, or enter `-` to clear one protocol. **Применить** (Apply) saves both lists and updates the host and container rules. **Назад** (Back) discards the draft.

If your provider has an inbound firewall, allow the ports you need from the table and your SSH port there. To change public ports from the command line, edit `ports` in `/etc/ufw/applications.d/matrix-up` and run `sudo matrix-up --firewall`. A separate `ufw allow` or `ufw deny` rule applies to the host. The profile controls the container port list. Inspect the profile with `sudo ufw app info Matrix-Public` and the active container filter with `sudo nft list table inet matrix_up`.

**Upgrading an existing server.** Fresh installations apply the profile automatically. On an existing server, update the installer and review published ports with `sudo docker ps --format 'table {{.Names}}\t{{.Ports}}'`. Add any custom ports you need in the panel before applying the profile for the first time. Applying it enables UFW and preserves existing host rules. Older installations may still have a rule for `7880/tcp`. Review these exceptions with `sudo ufw status numbered`.

By default the script selects the interfaces on the IPv4 and IPv6 default routes. If another interface receives public traffic, list **all** public interfaces in `/etc/matrix_up/firewall-interfaces`, one per line, and reapply the profile. Docker loads the filter before each start. On hosts with other Linux bridges, the filter also applies to inbound TCP/UDP traffic from the selected interfaces to those bridges.

## Use Telegram in Element

The bridge maps Telegram folders to Matrix spaces and carries over archived chats, pinned chats and notification settings. Channel comments appear in a thread under each post. You can reply in that thread with text or files. Polls work in both directions, and bot chats support buttons. On a new bridge, each user gets their own channel rooms, while supergroups and forums are shared. [Features of the telegram-bridge-advanced fork](https://github.com/kryptonmourog/telegram-bridge-advanced/blob/folder-spaces/README.md)

**Choose where to run the bridge** during installation or later from `sudo matrix-up`. Both options require a Telegram application `api_id` and `api_hash`. [Get them from my.telegram.org](https://my.telegram.org/apps)

| Bridge location | When to use it | How it connects |
|---|---|---|
| Matrix server | The server can reach Telegram | The playbook runs the fork's image locally. If you enable Xray in the installer, the bridge uses its SOCKS5 proxy. |
| Separate VPS | Another server has access to Telegram | Enter the VPS address and SSH port. The installer shows its public SSH key. Add it for the root account on the VPS manually or use the password login offered by the installer. The bridge connects back to Matrix through wsproxy, so the VPS needs no inbound port for bridge traffic. |

The separate VPS setup requires Docker Compose on the Matrix server. The installer adds the missing Compose plugin for Ubuntu’s Docker packages or Docker CE. If you installed Docker manually, check that `docker compose version` works.

Enable **encryption** to encrypt new direct chats on the Matrix side. In these rooms Element may warn that the sender’s signature is unverified. For a separate VPS, the installer also offers **direct media**. The bridge then serves channel and supergroup files on demand. Point a separate media subdomain, such as `tm.example.org`, to the **Matrix server**. [Separate VPS setup](https://github.com/kryptonmourog/telegram-bridge-advanced-ansible/blob/main/README.md)

**First login.** Open a direct chat with `@telegrambot:example.org` in Element, substituting your base domain. Send `login qr` and scan the QR code in Telegram. The bridge will create your rooms and spaces. Send `help` in the bot chat to list its commands, or `!tg settings` in a bridged room to see that room's settings. [Bridge commands and settings](https://github.com/kryptonmourog/telegram-bridge-advanced/blob/folder-spaces/docs/INSTALL.md)

## Manage and update the server

To move Ketesa to `https://ketesa.example.org/`, point the subdomain at the server. In `sudo matrix-up`, open **Адреса веб-интерфейсов → Ketesa** (Web interface addresses → Ketesa). Enter `ketesa.example.org` and the path `/`. Review the URL and confirm. The panel saves the settings and runs the playbook. If Ketesa is disabled, the panel saves the address for the next time you enable it.

For Element Web and Element Admin, this menu asks only for the domain. If Element Web already runs under a subpath, the panel shows the current path and the new address at the domain root (`/`). The move takes effect when you confirm. Moving Element Web also updates the base domain used in Synapse email links and the map style URL. When enabling Ketesa or Element Admin, the panel checks that another web interface is not using the selected address. The panel backs up `vars.yml` before editing it.

| Task | Command | What it does |
|---|---|---|
| Open the control panel | `sudo matrix-up` | Shows service status and the log. Lets you add or remove an admin interface or the bridge. |
| Update the server | `sudo matrix-up --update` | Updates the playbook and roles, then applies the existing `vars.yml`. Also updates a separate bridge managed by the installer. |
| Update using the current installer | `sudo matrix-up --update --no-self-update` | Skips the installer's own update. By default it checks for a newer release first and switches automatically within the same major version. |
| Change settings and reinstall | `sudo matrix-up --install` | Applies the answers to the existing `vars.yml`. Saves the previous file alongside it as `vars.yml.bak-DATE` when it changes. |

**Already running Matrix?** If an older installation has no `matrix-up` command, run the download and install command above. When the script finds the existing playbook configuration, it opens the control panel in your terminal. You can switch a local upstream mautrix-telegram bridge to the fork and keep its database and login, or bring a manually installed VPS bridge using wsproxy under the panel's management. Removing a managed bridge leaves the Matrix rooms in place and gives you the option to keep the bridge database and sessions.

The first installation uses the template. A reinstall keeps manual settings in `vars.yml`, including Docker and TLS settings, lists and multiline values. In a terminal, the wizard uses current inventory domains and switches as its initial answers. When providing input through stdin, you can supply those answers in `/etc/matrix_up/matrix.env`. For existing passwords and keys the wizard uses the inventory values. If a secret comes from Ansible Vault or a Jinja expression, provide its current value in `matrix.env` for the wizard. The inventory keeps the original secret reference.

The wizard prepares both `vars.yml` and `inventory/hosts` before replacing them. Changing the Matrix hostname keeps the original Ansible inventory hostname and its entire host variables directory. When `hosts` changes the wizard saves a `hosts.bak-*` copy. The chosen Telegram mode determines the bridge group and the contents of the block marked `matrix-up: мост Telegram`. Keep manual settings outside this block.

**What an update changes.** The `--update` command runs without prompts. It uses the existing `vars.yml` and updates the playbook to the tested revision if the installed one is older. It can update individual playbook, proxy and bridge image settings. Installer release `v1.3.3` uses bridge image `v0.2611.0-adv.3` for new installations. Earlier pinned releases of the official `v0.2611.0-adv.N` image move to this version, keeping the database and sessions. The floating `v0.2611.0-adv` tag updates on pull. Source builds and custom images keep their settings. [Release history](https://github.com/kryptonmourog/matrix-instruction-and-configs/releases)

## Files and troubleshooting

| Location | Contents |
|---|---|
| `/etc/matrix_up/matrix.env` | Setup answers and generated secrets for reinstalls. The installer migrates the old `.env` from its script directory and imports missing values from an existing playbook configuration. The admin password is kept out of this file. |
| `inventory/host_vars/<Matrix hostname>/vars.yml` in the playbook directory | Service settings. The installer prints the full path when it finishes. |
| `/var/log/matrix_up.log` | Detailed step output in the interactive gum interface. On failure the terminal shows the last few lines. In `--plain` mode step output goes to the terminal. |

<details>
<summary>The bridge reports <code>Failed to verify with recovery key</code> after reinstallation</summary>

This can happen when the Matrix server still holds the bot's cross-signing keys from a previous bridge database. During local installation the script tries to replace the old key automatically. On a separate VPS, stop the bridge, back up its database, set the value of the `recovery_key` entry in the `kv_store` table to `overwrite`, then start the bridge again.

</details>

## Testing the control panel

On a small terminal, **Состояние сервера** opens a scrollable status page. Press `q` to return to the menu. In the address editor, Esc goes back one step and keeps previously submitted values in the draft. In plain mode, enter `<` in an input field to go back.

The tests press keys in tmux, read the visible screen and check what the installer saved. On Linux, install tmux, bubblewrap, Python 3 with PyYAML and Jinja2, and the gum version pinned in the script. With gum on `PATH`, run this from the checkout.

```bash
python3 tests/test_panel.py -v
```

To use the installer's copy of gum, set `GUM=/usr/local/lib/matrix_up/gum-2.0.2/gum`. If Ubuntu restricts user namespaces, run `sudo env GUM=/path/to/gum /usr/bin/python3 tests/test_panel.py -v`. The tests use a temporary filesystem with networking disabled. Stand-ins record the Ansible, UFW and nftables commands when settings are applied. GitHub Actions runs the same scenarios on Ubuntu.

## Project resources

- [Installation script](scripts/matrix_up.sh) and [configuration templates](configs/).
- [Ansible installation guide](https://docs.google.com/document/d/1Dox26X0Rt3AuAhWyyuIXTLwvM6RRhxVPvqRuELNR2ws) and [video walkthrough](https://www.youtube.com/watch?v=l7BLIRAxqzs), both in Russian.
- [Script installation video](https://www.youtube.com/watch?v=GGaM5asQGxE) in Russian, recorded before v1.0.0.

This project uses the [GNU GPL v3.0](LICENSE). Parts of the Xray JavaScript code are adapted from [3X-UI](https://github.com/MHSanaei/3x-ui).
