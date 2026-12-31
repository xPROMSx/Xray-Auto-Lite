<div align="center">

[🇷🇺 Русский](README.md) · 🇬🇧 **English**

<img src="docs-site/assets/readme/architecture-en.png" alt="XRAY AUTO LITE. Your personal proxy server on a VPS. One or two domains, lightweight stack, updates and VPS security." width="900">

<h1 align="center">XRAY AUTO LITE</h1>

<h2>Automated Xray-core and Nginx installation on a VPS</h2>

<p>VLESS REALITY Vision · VLESS XHTTP TLS · Nginx</p>

[![Install](https://img.shields.io/badge/Install-E28A23?style=for-the-badge)](#installation)
[![Update](https://img.shields.io/badge/Update-287F78?style=for-the-badge)](#installation-vs-update)
[![Support](https://img.shields.io/badge/Support-Donate-EA4AAA?style=for-the-badge)](#support-development)

[![Downloads](https://img.shields.io/github/downloads/xPROMSx/Xray-Auto-Lite/total?label=Downloads)](https://github.com/xPROMSx/Xray-Auto-Lite/releases)
[![Ubuntu](https://img.shields.io/badge/Ubuntu-24.04%20%7C%2026.04-E95420?logo=ubuntu&logoColor=white)](#installation)
[![Debian](https://img.shields.io/badge/Debian-13-A81D33?logo=debian&logoColor=white)](#installation)

[📣 Telegram](https://t.me/promsdev) · [📦 Releases](https://github.com/xPROMSx/Xray-Auto-Lite/releases) · [🐛 Issues](https://github.com/xPROMSx/Xray-Auto-Lite/issues)

<a href="https://xpromsx.github.io/3x-ui-auto-nginx/en/premium/#demo">
  <picture>
    <source media="(max-width: 680px)" srcset="docs-site/assets/readme/vpm-en-dark-mobile.png" />
    <source media="(prefers-color-scheme: light)" srcset="docs-site/assets/readme/vpm-en-light.png" />
    <img src="docs-site/assets/readme/vpm-en-dark.png" width="900" alt="Try the VPS PREMIUM MANAGER demo in your browser">
  </picture>
</a>

</div>

**XRAY AUTO LITE** is a free, lightweight [Xray-core](https://github.com/XTLS/Xray-core) installer for running your own proxy server on a VPS. It uses Xray and Nginx without a web panel, database or Docker. Use one domain for REALITY or XHTTP, or two for both connections. The installer sets up VPS security, certificates and routing, and a terminal-based manager handles ongoing maintenance, client management, and backups.

If you need a full-featured 3X-UI web panel, use [**3X-UI AUTO NGINX**](https://github.com/xPROMSx/3x-ui-auto-nginx).

> [!IMPORTANT]
> **Download the [latest manager](#download-manager) before installing, updating or managing your server.** Running a previously downloaded file does not update it. On an existing LITE installation, choose **4 - Update**, not **1 - Install**.

<a id="why-this-project"></a>

## ✨ Why this project?

- **Lightweight stack.** Xray-core and Nginx without a web panel, database or containers. Fewer background processes and components to maintain.
- **One or two domains.** Choose VLESS RAW REALITY Vision or VLESS XHTTP TLS on one domain, or both connections on two domains sharing TCP port 443.
- **Secure by default.** Xray runs as a dedicated unprivileged user, internal service ports stay private, and subscriptions are served over HTTPS.
- **VPS protection.** A firewall preserves SSH access. Enhanced security, enabled by default, adds Fail2ban, encrypted DNS and automatic security updates for the OS and Nginx.
- **Updates without reinstalling.** Get the latest manager, Xray-core and GeoIP / GeoSite databases while retaining settings, certificates and client data.
- **Easy client management.** English and Russian terminal menus, VLESS links, QR codes, and RAW, JSON and Clash / Mihomo subscriptions.
- **Modern Nginx Stable.** Native HTTP/2 reverse proxying, complete cover websites, and automatic Let's Encrypt certificate issuance and renewal.
- **Preconfigured routing.** Blocks BitTorrent and access to private networks. During installation, you can also choose to block Russian IP addresses, domains and selected IP-check services.
- **Backup and restore.** A compact archive of settings, clients and keys lets you restore your proxy on the same VPS or another one running the same OS, version and architecture.
- **Telegram Web Proxy Manager.** Run a separate Telegram proxy on the same VPS.

The project is completely free, with no paid feature restrictions or mandatory subscriptions.

<p align="center">
<a href="docs/SUPPORT.en.md"><img src="docs-site/assets/readme/support.png" alt="Support development: help fund test VPS servers, maintenance and documentation." width="586"></a>
</p>

<a id="installation"></a>
<a id="quick-start"></a>
<a id="download-manager"></a>

## 🚀 Getting started

**Supported operating systems:**

- Ubuntu 24.04 LTS
- Ubuntu 26.04 LTS
- Debian 13

Architecture: x86-64 (amd64).

You need a VPS with root SSH access, one or two hostnames with DNS records pointing to it, and accessible TCP ports 80 and 443.

> [!WARNING]
> Use a dedicated VPS. A clean installation replaces the existing proxy stack and removes its data. Migration from 3X-UI AUTO NGINX is not supported.

Connect to the VPS over SSH as root and run:

```bash
curl -fL https://github.com/xPROMSx/Xray-Auto-Lite/releases/latest/download/xray-latest.sh -o xray-latest.sh && bash xray-latest.sh
```

The command downloads the latest published stable release. Installation requires a stable version to be available in [Releases](https://github.com/xPROMSx/Xray-Auto-Lite/releases). If curl is not installed, run `apt-get update && apt-get install -y curl` first.

After selecting your language, the main menu opens. For a fresh installation, select **1 - Install**.

<p align="center">
<img src="docs-site/assets/readme/menu-en.png" alt="XRAY AUTO LITE v1.1.0 main menu: install, clients, Telegram Web Proxy Manager, update and backup" width="512">
</p>

### What does the installer ask?

1. **Connection profile.** Choose REALITY, XHTTP or both. The first two options require one hostname; the third requires two distinct hostnames.
2. **Hostnames.** Enter your configured hostnames without `https://` or a path. Their DNS records must point to your VPS for HTTPS certificate issuance to succeed.
3. **Block Russian IP addresses, domains and selected IP check services? [Y/n]** The default is yes (Enter or Y). Recommended if Russian websites and apps should connect directly from your device instead of through an overseas VPS. If you need to access those resources through the proxy, choose N. These restrictions apply only to Xray client traffic.
4. **Enhance VPS security? [Y/n]** We recommend keeping Y. The manager sets up SSH protection, automatic security updates, encrypted DNS queries and a swap file if needed.

After installation, the manager displays the first client's links and subscriptions. Import a subscription into a compatible client app and test the connection.

### Managing your installation

- **2 - Client management:** create, enable, disable and delete clients; view links, subscriptions and QR codes.
- **3 - Telegram Web Proxy Manager:** install and maintain a separate Telegram proxy on supported Ubuntu versions.
- **4 - Update:** update the project, Xray core and geodata without reinstalling.
- **5 - Backup and Restore:** create, list and restore backup archives.

Download the latest manager using the [command above](#download-manager) whenever you start a new management session.

[Detailed XRAY AUTO LITE installation and maintenance guide (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/xray-auto-lite/)

<a id="connection-profiles"></a>

## 🚀 Connection profiles

| Profile | Hostnames | When to choose it |
| --- | --- | --- |
| 1. VLESS RAW REALITY Vision | 1 | A primary connection with broad client compatibility. |
| 2. VLESS XHTTP TLS (HTTP/2, stream-one) | 1 | When you want XHTTP through Nginx and your client supports it. |
| 3. Both connections | 2 | When you want two connection options on one VPS and the ability to switch between them. |

If you have two hostnames, we recommend the combined profile: both connections share TCP port 443. Each client's subscription includes both connections. RAW, JSON and Clash / Mihomo formats are intended for compatible client apps.

<a id="security"></a>

## 🔐 Security

Xray runs as a dedicated unprivileged user. Subscriptions are served over HTTPS and internal service ports remain private. Firewall configuration preserves existing SSH access.

Private IP ranges and BitTorrent are blocked regardless of your choice about Russian resources. If enabled, the additional restriction blocks Russian IP addresses, domains and selected IP-check services. The rules cannot identify every Russian resource; configure routing in your client to access those resources directly.

Enhanced security is offered during installation and enabled by default:

- SSH brute-force protection with Fail2ban.
- Automatic OS security and Nginx Stable updates.
- DNS-over-TLS to encrypt DNS queries.
- Swap file setup when needed.

<a id="cover-sites"></a>

## 🌐 Cover website

The installer deploys a complete website on each selected hostname and automatically issues and renews Let's Encrypt certificates.

Official Nginx Stable provides native HTTP/2 reverse proxying. No additional web servers are required.

<a id="installation-vs-update"></a>

## 🔄 Update

Connect to the VPS over SSH as root and download the latest manager:

```bash
curl -fL https://github.com/xPROMSx/Xray-Auto-Lite/releases/latest/download/xray-latest.sh -o xray-latest.sh && bash xray-latest.sh
```

Select **4 - Update**. The manager downloads the latest stable version and updates Xray-core and the GeoIP / GeoSite databases, retaining settings, certificates and client data. No reinstallation is needed.

The update menu displays the previous and current versions of the project, Xray core and geodata. Geodata is refreshed even when the core version has not changed.

<a id="backup-restore"></a>

## 💾 Backup and restore

Select **5 - Backup and Restore** to create an archive, view saved backups with their creation dates and sizes, or select an archive to restore.

A backup contains connection settings, hostnames, clients, keys and subscription data. It excludes binaries, system packages, certificates and Telegram Web Proxy Manager data, keeping the archive compact.

- **Create a backup:** keep a copy of the archive from `/var/backups/xray-auto-lite/` outside the VPS. It contains sensitive data, so do not publish it.
- **Restore a backup:** use a VPS with the same OS, version and architecture. The original hostnames must point to the destination server. Upload the archive to it and select the restore option in the manager.
- The manager installs the required components, regenerates configurations, subscriptions and cover websites, and obtains HTTPS certificates. Existing connection credentials are preserved.

> [!WARNING]
> Restoring a backup replaces the settings and clients of the current LITE installation. XRAY AUTO LITE and 3X-UI AUTO NGINX backup archives are not interchangeable.

<a id="telemt-web-manager"></a>

## ✈️ Telegram Web Proxy Manager

[Telegram Web Proxy Manager](https://github.com/xPROMSx/telegram-web-proxy-manager) is an independent companion project for running a personal Telegram web proxy with HTTPS and a cover website.

XRAY AUTO LITE lets you install TWPM on the same VPS, sharing Nginx while using a separate hostname. TWPM is optional and managed independently. This setup is supported on Ubuntu 24.04 LTS and Ubuntu 26.04 LTS.

## 📚 VPS and 3x-ui guides

- [XRAY AUTO LITE: installation and maintenance (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/xray-auto-lite/)
- [Choosing a connection protocol (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/protocols/)
- [Xray clients for Windows, Android, iOS and macOS (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/clients/)
- [VPS security (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/security/)
- [SSH key setup (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/ssh-keys/)
- [Adding an outbound connection (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/import-reality/)
- [3x-ui routing rules (Russian)](https://xpromsx.github.io/3x-ui-auto-nginx/guides/routing/)

The 3x-ui guides cover a separate project. Use the dedicated LITE guide to install XRAY AUTO LITE.

## 🤝 Credits

XRAY AUTO LITE is developed by [xPROMSx](https://github.com/xPROMSx) as an independent project. It uses [XTLS/Xray-core](https://github.com/XTLS/Xray-core) directly and builds on experience from 3X-UI AUTO NGINX. Third-party authors retain their rights and existing licenses.

Original xPROMSx developments and modifications are offered under [GNU GPL-3.0-only](LICENSE). Copyright (C) 2026 xPROMSx contributors. License scope, code provenance and third-party notices are documented in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**© xPROMSx · [github.com/xPROMSx/Xray-Auto-Lite](https://github.com/xPROMSx/Xray-Auto-Lite)**

When redistributing our code, retain authorship and visible attribution, and identify modified versions as such. Full terms: [docs/NOTICE.md](docs/NOTICE.md).

<a id="windows-flag-emojis"></a>

## 🖥️ Country flags on Windows 11

If you see two-letter country codes (`FI`, `DE`, `US`) instead of flags when opening the **3x-ui** panel in **Chrome, Edge, or Brave** on Windows 11, try our small companion project [**Flag Emojis Windows Installer**](https://github.com/xPROMSx/flag-emojis-windows-installer). It restores flag emoji display, preserves the original Windows font, and lets you roll back the change.

## 💎 VPS PREMIUM MANAGER

Manage your VPS from one menu. Choose 3X-UI with a web panel or XRAY without one. Add Telegram Proxy and AdGuard Home to either setup or install them separately.

- Exclusive Premium features
- Early access to major updates
- A private community and technical support
- A say in which features come next

You can still use each standalone project for free without a subscription.

[**Explore VPS PREMIUM MANAGER**](https://xpromsx.github.io/3x-ui-auto-nginx/en/premium/)

<a id="support-development"></a>

## ❤️ Support Development

If you find this project useful, you can voluntarily support its continued development. The project and its features remain free regardless of donations.

- **🌍 International:** [Support via Tribute (bank card)](https://web.tribute.tg/d/S0p)
- **🇷🇺 Russia:** [Support via SBP / Mir (bank app)](https://pay.cloudtips.ru/p/9f240c8b)
- [All donation methods](docs/SUPPORT.en.md) — including USDT, USDC, and Bitcoin.

<div align="center">

**Your VPS. Your connections. Your own proxy server.**

⭐ If you like the project, consider giving it a [Star on GitHub](https://github.com/xPROMSx/Xray-Auto-Lite). It helps others discover the project.

[Releases](https://github.com/xPROMSx/Xray-Auto-Lite/releases) · [Issues](https://github.com/xPROMSx/Xray-Auto-Lite/issues) · [Telegram](https://t.me/promsdev)

</div>
