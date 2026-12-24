## NVR Setup Instructions

This folder has all the instructions for setting up the NVR: Frigate behind Caddy, plus Watchtower, all in docker containers.  Frigate does face recognition itself (see `frigate-config.yaml`).

### Server Info

This is run on an older Dell Precision 5300 with an Nvidia Quadro P2000 and a USB Coral TPU, running Ubuntu 26.04 LTS.  There are a few extra steps to get the server running.

The Coral needs nothing on the host.  The Frigate image ships its own `libedgetpu`, and `compose.yaml` passes the device in with `/dev/bus/usb`.

Fix console size on a 4k screen

```shell
sudo sed -i 's/FONTSIZE=.*/FONTSIZE="16x32"/g' /etc/default/console-setup
```

Set up some stuff for sudo

```shell
echo '%sudo  ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/00-sudo-group
sudo chmod 0440 /etc/sudoers.d/00-sudo-group
```

Keep the machine running with the lid closed, and blank the screen after a minute

```shell
grep -qxF 'HandleLidSwitch=ignore' /etc/systemd/logind.conf 2>/dev/null || \
  printf '[Login]\nHandleLidSwitch=ignore\n' | sudo tee -a /etc/systemd/logind.conf
sudo sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="consoleblank=60"/' /etc/default/grub
sudo update-grub
```

Now set up docker stuff

```shell
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources > /dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

Prepare the Nvidia driver and stuff for containers.  Stay on the `580-server` driver: the Quadro P2000 is a Pascal card, and Nvidia 590 and later drop Pascal.

```shell
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey -o /etc/apt/keyrings/nvidia-container.asc
sudo chmod a+r /etc/apt/keyrings/nvidia-container.asc
sudo tee /etc/apt/sources.list.d/nvidia-container.sources > /dev/null <<'EOF'
Types: deb
URIs: https://nvidia.github.io/libnvidia-container/stable/deb/$(ARCH)
Suites: /
Architectures: amd64
Signed-By: /etc/apt/keyrings/nvidia-container.asc
EOF
sudo apt update
sudo apt install -y nvidia-container-toolkit linux-generic-hwe-26.04 linux-modules-nvidia-580-server-generic-hwe-26.04 nvidia-utils-580-server libnvidia-decode-580-server
sudo nvidia-ctk runtime configure --runtime=docker
```

Turn on `live-restore`.  This adds it to the `daemon.json` that `nvidia-ctk` just wrote, keeping the `nvidia` runtime.

```shell
sudo python3 - <<'EOF'
import json

path = '/etc/docker/daemon.json'
with open(path) as f:
    config = json.load(f)
config['live-restore'] = True
with open(path, 'w') as f:
    json.dump(config, f, indent=4)
EOF
sudo systemctl restart docker
```

### Media storage

Recordings go to `/mnt/media`, an ext4 disk over iSCSI.  Log in to the target, filling in the portal address and target name, then find the filesystem UUID in the `blkid` output.

```shell
PORTAL='PORTAL_ADDRESS'
TARGET='TARGET_NAME'
sudo apt install -y open-iscsi
sudo systemctl enable --now iscsid open-iscsi
sudo iscsiadm -m discovery -t sendtargets -p "$PORTAL"
sudo iscsiadm -m node -T "$TARGET" -p "$PORTAL" --op update -n node.startup -v automatic
sudo iscsiadm -m node -T "$TARGET" -p "$PORTAL" --login
sudo blkid
```

Mount it with a systemd unit, filling in the UUID

```shell
FS_UUID='FILESYSTEM_UUID'
sudo tee /etc/systemd/system/mnt-media.mount > /dev/null <<EOF
[Unit]
Description=Media storage
Requires=iscsid.service
After=network-online.target iscsid.service
Wants=network-online.target

[Mount]
What=/dev/disk/by-uuid/$FS_UUID
Where=/mnt/media
Type=ext4
Options=_netdev,rw,x-systemd.requires=iscsid.service

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now mnt-media.mount
findmnt /mnt/media
```

Once `findmnt` shows the disk, make docker depend on it, so Frigate can't start and record to the system disk when the mount is missing

```shell
sudo install -m 0755 -d /etc/systemd/system/docker.service.d
sudo tee /etc/systemd/system/docker.service.d/override.conf > /dev/null <<'EOF'
[Unit]
Requires=mnt-media.mount
After=mnt-media.mount
EOF
sudo systemctl daemon-reload
sudo systemctl restart docker
```

### Updates

Let unattended upgrades cover Ubuntu (including `-updates` and `-backports`), Docker and the Nvidia toolkit, and reboot at 02:00 when needed

```shell
sudo apt install -y unattended-upgrades
sudo tee /etc/apt/apt.conf.d/52unattended-upgrades-local > /dev/null <<'EOF'
Unattended-Upgrade::Allowed-Origins {
    "${distro_id}:${distro_codename}-updates";
    "${distro_id}:${distro_codename}-backports";
    "Docker:${distro_codename}";
    "https\://nvidia.github.io/libnvidia-container/stable:";
};
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "02:00";
EOF
```

Give it a reboot for good measure

```shell
sudo reboot
```

### Maintenance

- After a kernel update, check `nvidia-smi`.  If it fails, check that the headers and `linux-modules-nvidia-580-server-*` package for the running kernel are installed:

  ```shell
  dpkg -l "linux-headers-$(uname -r)" "linux-modules-nvidia-580-server-$(uname -r)"
  ```

- Because of `live-restore`, stopping Docker leaves containers running.  Stop Frigate itself before unmounting `/mnt/media`.
- Frigate's image is pinned in `compose.yaml` and Watchtower only reports new versions.  Read the release notes and change the tag by hand.
