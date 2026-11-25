# Tailscale Setup and the firewalld Problem

Written 2026-11-22. Tailscale is the stopgap tunnel while the WireGuard setup is being prepared (see `wireguard-setup-notes.md`).

## 1. Final working state

- Desktop: `pop-os` (Pop!_OS), Tailscale address `100.92.195.96`.
- iPhone: `iphone173`, `100.98.35.27`. Connects directly over mobile data (no relay).
- Laptop: `bob` (Windows), `100.120.229.2`. Not used yet; offline until Tailscale is started on it.
- iPad: not added yet.
- A test page on the desktop (`~/tstest/index.html`, served on port 8000) loads on the iPhone at `http://100.92.195.96:8000` with Wi-Fi off.
- The fix that made it work: `tailscale0` was added to firewalld's `trusted` zone.

## 2. Setup steps that were used

1. Install on the desktop: `curl -fsSL https://tailscale.com/install.sh | sh`
2. Log in: `sudo tailscale up`, open the printed URL, sign in.
3. Install the Tailscale app on the iPhone from the App Store and sign in with the same account.
4. Test page, served only on the Tailscale address (so nothing else can reach it):
   ```bash
   mkdir -p ~/tstest && echo "hello from my desktop" > ~/tstest/index.html
   cd ~/tstest
   python3 -m http.server 8000 --bind 100.92.195.96
   ```
5. On the phone, with Wi-Fi off: `http://100.92.195.96:8000` (the `http://` matters).

## 3. Things that went wrong along the way (small ones)

- `python3 -m http.server` serves **whatever folder it was started in**. Started in `~` or in the project folder, it showed a file list and exposed those files to the tailnet. Always `cd` into the folder you mean to serve first.
- The first test showed the phone as `direct 192.168.86.x`. That is a home Wi-Fi address, so it proved nothing about remote access. Turn Wi-Fi off on the phone for the real test.
- A request in the server log from `100.92.195.96` is the desktop talking to itself. A request from the phone shows `100.98.35.27`.

## 4. The real problem: firewalld rejected the traffic

**Symptom:** Safari on the phone said "couldn't connect to the server", even though the tunnel was up and the server was running.

**Cause:** firewalld was active (not ufw, which was inactive). `enp6s0` was in the `home` zone, but `tailscale0` was in no zone, so it fell into the default `public` zone, which rejects everything except a few services like SSH. The reject sends an ICMP "admin-prohibited" error back, which the phone shows as a connection failure.

Why it was confusing:
- Tailscale adds its own iptables chain (`ts-input`) that accepts all traffic on `tailscale0`. In nftables, an accept in one table does not stop another table (firewalld's) from rejecting the same packet.
- `tcpdump` showed the phone's SYN packets arriving, so it looked like the desktop was ignoring them. My `port 8000` filter hid the ICMP rejection.

**Fix:**
```bash
sudo firewall-cmd --permanent --zone=trusted --add-interface=tailscale0
sudo firewall-cmd --reload
firewall-cmd --get-active-zones        # tailscale0 should be listed under trusted
```

Trade-off: `trusted` accepts everything arriving from the tailnet. That is fine for your own devices. Only sign in devices you own, and use Tailscale's access controls if that changes.

Narrower alternative (one port only): `sudo firewall-cmd --zone=public --add-port=8000/tcp` (add `--permanent` to keep it).

## 5. How it was diagnosed (the order, for next time)

Each step ruled something out:

1. `tailscale status`: shows each device and whether the connection is `direct` or `relay`. Direct means fast.
2. `tailscale ping <device>`: confirms the tunnel works end to end. Pong came back, so the tunnel was fine.
3. `ss -tlnp | grep 8000`: confirms the server listens on the Tailscale address. It did.
4. `sudo ufw status`: inactive, so not the firewall I assumed.
5. `sudo iptables -S INPUT` and `sudo nft list ruleset | grep -iE 'drop|reject|ts-|tailscale'`: showed Tailscale's accept rule, but also the `reject ... admin-prohibited` lines that belong to firewalld.
6. `sudo tcpdump -i tailscale0 -n port 8000` while loading the page on the phone: SYN packets arrived but no reply, so the desktop accepted the packets and did not answer.
7. `nstat -az TcpExtIPReversePathFilter IpInAddrErrors TcpExtListenDrops`, before and after a phone load: counters did not move, ruling out reverse-path filtering and a full listen queue.
8. `ip rule` and `ip route show table 52`: routing for the phone was correct.
9. `systemctl is-active firewalld`, `firewall-cmd --get-active-zones`: firewalld active, `tailscale0` in no zone. That was the cause.

Lesson: when packets arrive but nothing answers, check **every** firewall layer (`ufw`, `iptables`, `nft`, `firewalld`), and capture without a port filter so ICMP errors show up.

## 6. Quick commands to remember

| What | Command |
|---|---|
| Device list and direct/relay | `tailscale status` |
| Test one device | `tailscale ping <name>` |
| This machine's Tailscale IP | `tailscale ip -4` |
| Who is listening on a port | `ss -tlnp \| grep <port>` |
| Active firewalld zones | `firewall-cmd --get-active-zones` |
| What a zone allows | `sudo firewall-cmd --zone=trusted --list-all` |
| Watch tunnel traffic | `sudo tcpdump -i tailscale0 -n` |

## 7. Cleanup and next steps

- Stop the test server with Ctrl+C when finished. `~/tstest` can be deleted.
- Bind real services to the Tailscale address (`100.92.195.96`), not `0.0.0.0`, so the tunnel is the only way in.
- Keep the desktop from suspending (a locked screen is fine).
- Start Tailscale on `bob` and add the iPad when needed.
- WireGuard later: the same firewalld issue will apply to `wg0`. See `wireguard-setup-notes.md`.
