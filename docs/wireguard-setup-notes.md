# WireGuard Setup Notes (hub-and-spoke, desktop as server)

Written 2026-11-22 during a forge-idea session. Give this file back to Claude to resume.

## 1. Context and decisions

- Goal: a private network so an iPhone, iPad and laptop can reach services on the home Linux desktop. Later project (not this one): the "cloud mimic" for photo backup, video/manga/anime streaming, notes.
- Desktop (Linux) is the hub and server. Clients: iPhone, iPad, laptop. The laptop was running Windows with Tailscale earlier, so a Windows WireGuard client may be needed.
- Tunnel only. Cloud services are a separate project that listens only on the tunnel address.
- Decided: use Tailscale now as a stopgap. Do WireGuard once the network is checked (CGNAT test below).
- **Update 2026-11-23: WireGuard at home is on hold.** Double NAT is confirmed (home router WAN starts 192.168.1.x), the ISP gateway's admin page showed no IP Passthrough or port forwarding, and the user does not want to open ports to the internet. WireGuard needs one inbound UDP port, so Tailscale (outbound only, direct connection already working) is the chosen transport. Revisit only if (a) the gateway exposes passthrough/forwarding, for example under a Firewall menu that needs the gateway's Device Access Code (check the sticker on the gateway), or (b) a small VPS is rented as the always-reachable hub, so nothing at home is exposed.
- Own tunnel program (custom or WireGuard-compatible userspace) is parked as a possible later learning project. The official iOS WireGuard app only speaks the WireGuard protocol, so a custom protocol would need a Mac, Xcode, Swift and a paid Apple developer account for the Network Extension entitlement (verify against Apple docs).
- The desktop must stay awake. A locked screen is fine, suspend is not.

## 2. Concepts in plain words

- **Key pair**: every device has a private key (secret, never shared) and a public key (given to peers). A peer is identified by its public key.
- **Peer**: a device you allow to connect. The server lists each client as a `[Peer]`.
- **Tunnel address**: a private IP given to each device inside the tunnel, e.g. 10.8.0.1 for the desktop, 10.8.0.2 for the iPhone. Choose a subnet that does NOT overlap your home LAN (check your router, often 192.168.0.x or 192.168.1.x).
- **AllowedIPs**: two jobs. It is a routing table (which destinations go into the tunnel) and an access list (which source addresses a peer may use).
  - On the server, each peer's AllowedIPs is that peer's own tunnel address, e.g. 10.8.0.2/32.
  - On a client, AllowedIPs = 10.8.0.0/24 means only tunnel traffic goes through it (split tunnel). Using 0.0.0.0/0 would send ALL traffic through the desktop. Do not do this.
- **Endpoint**: the public address and port a client uses to find the server, e.g. myname.duckdns.org:51820. Only clients need it.
- **PersistentKeepalive**: a small packet every N seconds that keeps NAT mappings open. Set 25 on clients.
- **Handshake**: WireGuard is silent until traffic flows. "Latest handshake" in `wg show` is the best sign it works.
- **NAT / port forward**: your router hides the desktop. A port forward tells the router "UDP 51820 goes to the desktop".
- **DDNS**: your home public IP changes occasionally. Dynamic DNS keeps a stable hostname pointing at it.

## 3. Step 0: check for CGNAT (do this first)

1. Open the router admin page and note the WAN / Internet IP.
2. On the desktop, run `curl ifconfig.me`.
3. If the two match: no CGNAT, WireGuard can work. Go on.
4. If they differ, or the WAN IP is in 100.64.0.0 to 100.127.255.255: CGNAT. Port forwarding will NOT work. Options: stay on Tailscale, rent a small VPS as relay, or ask the ISP for a public IPv4 (often free or cheap).
5. Also note whether the router has an IPv6 address; it can sometimes be used, but the phone's network needs IPv6 too.

## 4. Information to collect before starting

- Router make and model, and how to reach its admin page (often 192.168.0.1 or 192.168.1.1).
- **Network findings (2026-11-23, from `tracepath -n 1.1.1.1` on the desktop):** hop 1 is 192.168.86.1 (the home router, probably Google/Nest Wifi), hop 2 is 192.168.1.254 (a second private address, which is the default address of AT&T-style ISP gateways), hop 3 onward is public ISP space. So this looks like **double NAT** (ISP gateway, then the home router), not CGNAT, because the second private hop is inside the home and the next hop is a public address. Still to verify: the home router's WAN IP (in the Google Home app) and whether the ISP gateway admin page at http://192.168.1.254 offers port forwarding or IP Passthrough. The desktop has no global IPv6 address (only Tailscale's), so IPv6 is not an option.
- For WireGuard through double NAT, either (a) put the ISP gateway in IP Passthrough mode so the home router gets the public IP, or (b) forward UDP 51820 on the ISP gateway to the home router's WAN address, then forward UDP 51820 on the home router to the desktop (192.168.86.67, make it a DHCP reservation first).
- Home LAN subnet (so the tunnel subnet does not overlap). Observed: 192.168.86.x (the iPhone showed 192.168.86.26). That subnet is the default on Google/Nest Wifi routers, so the router may be one of those (unconfirmed). 10.8.0.0/24 does not overlap with it.
- Desktop OS is Pop!_OS (hostname pop-os), which is Ubuntu-based, so the apt commands above apply. Tailscale uses 100.64.0.0/10, which also does not overlap with 10.8.0.0/24.
- The desktop's LAN IP, ideally made static via a DHCP reservation in the router.
- Whether the router offers built-in DDNS (many do) or you will use a service such as DuckDNS.
- Desktop distro and kernel version (`uname -r`); WireGuard is built into Linux 5.6+.
- Whether the laptop is Windows or Linux.
- Result of the CGNAT test.

## 5. Server setup (desktop)

```bash
sudo apt install wireguard wireguard-tools qrencode   # Debian/Ubuntu; adjust for your distro
sudo -i
umask 077
mkdir -p /etc/wireguard && cd /etc/wireguard
wg genkey | tee server.key | wg pubkey > server.pub
```

Create `/etc/wireguard/wg0.conf` (permissions must be 600):

```ini
[Interface]
Address = 10.8.0.1/24
ListenPort = 51820
PrivateKey = <contents of server.key>

# Enable only if peers must reach each other (e.g. phone to laptop) through the desktop:
# PostUp   = sysctl -w net.ipv4.ip_forward=1; iptables -A FORWARD -i wg0 -o wg0 -j ACCEPT
# PostDown = iptables -D FORWARD -i wg0 -o wg0 -j ACCEPT

[Peer]
# iPhone
PublicKey = <iphone public key>
AllowedIPs = 10.8.0.2/32

[Peer]
# iPad
PublicKey = <ipad public key>
AllowedIPs = 10.8.0.3/32

[Peer]
# Laptop
PublicKey = <laptop public key>
AllowedIPs = 10.8.0.4/32
```

Start it and make it survive reboots:

```bash
sudo systemctl enable --now wg-quick@wg0
sudo wg show
```

Firewall: allow UDP 51820 inbound (ufw: `sudo ufw allow 51820/udp`). If you use ufw, also allow traffic on the wg0 interface to your service ports, and nothing else from outside.

**This desktop uses firewalld, not ufw** (ufw is inactive). Found while debugging Tailscale: firewalld is active, `enp6s0` is in the `home` zone, and any interface not assigned to a zone, such as `tailscale0` or `wg0`, falls into the default `public` zone, which rejects everything except a few services. It sends ICMP "admin-prohibited" back, so clients see "couldn't connect to the server" even though Tailscale's own iptables chain accepts the traffic (an accept in one nftables table does not override a reject in another).
For WireGuard on this machine:
- Open the port on the uplink zone: `sudo firewall-cmd --permanent --zone=home --add-port=51820/udp` (use the zone `enp6s0` is in).
- Put the tunnel interface in a trusted zone: `sudo firewall-cmd --permanent --zone=trusted --add-interface=wg0`, then `sudo firewall-cmd --reload`. Without this, services on 10.8.0.1 will be rejected exactly like the Tailscale test was.
- Check with `firewall-cmd --get-active-zones` and `sudo firewall-cmd --zone=trusted --list-all`.

## 6. Client setup (per device)

Generate the client's key pair. The easy way: let the iOS WireGuard app create keys, or generate them on the desktop and put the private key in the client config.

Client config (example for the iPhone):

```ini
[Interface]
PrivateKey = <iphone private key>
Address = 10.8.0.2/32
# DNS only if you run an internal DNS; leave out for now

[Peer]
PublicKey = <server public key>
Endpoint = myname.duckdns.org:51820
AllowedIPs = 10.8.0.0/24
PersistentKeepalive = 25
```

To load on iOS: save as `iphone.conf` on the desktop, run `qrencode -t ansiutf8 < iphone.conf`, then in the official WireGuard iOS app tap + and Create from QR code. Delete the config file afterwards, since it holds a private key.

Windows or Linux laptop: install the official WireGuard client and import the config file.

## 7. Router setup

1. Reserve a static LAN IP for the desktop (DHCP reservation).
2. Forward UDP 51820 to that LAN IP.
3. Set up DDNS (router built-in, or DuckDNS with a cron job or systemd timer updating the IP).

## 8. Testing

1. On the iPhone, switch Wi-Fi OFF so it is on mobile data, then enable the tunnel.
2. On the desktop: `sudo wg show` should show the peer with "latest handshake" within seconds, and transfer counters rising.
3. From the iPhone, open a page served on the desktop at http://10.8.0.1:PORT.
4. If there is no handshake, see troubleshooting.

## 9. Troubleshooting

- No handshake: check the CGNAT result, the port forward, the firewall, the DDNS name resolves to your current public IP, and the endpoint port is right.
- Handshake but no traffic: wrong AllowedIPs, wrong tunnel address, or the service is not listening on 10.8.0.1 / wg0.
- Works on mobile data but not on home Wi-Fi: usually NAT loopback ("hairpin") not supported by the router. At home, use the LAN address, or turn the tunnel off.
- Slow or large transfers stall: try `MTU = 1380` in the [Interface] section.
- Phone-to-laptop fails but phone-to-desktop works: forwarding between peers is not enabled (see the PostUp lines).

## 10. Security notes

- Keep private keys at permissions 600 and never paste them anywhere.
- Only UDP 51820 is exposed. WireGuard does not answer packets from unknown keys, so the port looks closed to scanners.
- Bind cloud services to the tunnel address (10.8.0.1) or to wg0, not 0.0.0.0, so the tunnel is the only way in.
- Revoke a lost device by deleting its [Peer] block and running `sudo wg syncconf wg0 <(wg-quick strip wg0)`.

## 11. Open questions to settle tomorrow

- CGNAT: yes or no?
- Router model and DDNS choice.
- Are services going to bind to wg0 only?
- Do peers need to reach each other (phone to laptop) or only the desktop?
- Laptop OS?
- Add a system-level guard so the desktop does not suspend (systemd sleep settings, or `systemd-inhibit`).
- Does the external drive mount at boot with `nofail`?
