#!/bin/bash
# Adapted from tests/fresh/{run,prepare}.sh in 3x-ui Auto Nginx.
# Copyright (C) 2026 xPROMSx contributors
# SPDX-License-Identifier: GPL-3.0-only
set -Eeuo pipefail
started=$SECONDS

[[ -r /dev/kvm && -w /dev/kvm ]] || { echo 'KVM device unavailable or inaccessible'; exit 1; }
distro=$1 profile=$2 mode=${3:-compatibility}
if [[ -n ${LITE_LOCAL_SOURCE_DIR:-} ]]; then
    workspace=/workspace
    sha=$(<"$LITE_LOCAL_SOURCE_DIR/sha")
else
    workspace=$(git rev-parse --show-toplevel)
    sha=$(git rev-parse HEAD)
fi
if (( EUID == 0 )); then sudo() { "$@"; }; fi
work_root=${LITE_WORKDIR_ROOT:-${TMPDIR:-/tmp}}
mkdir -p "$work_root"
work=$(mktemp -d "$work_root/lite-fresh.XXXXXX")
work_started=$SECONDS
container=
pebble_pid= dns_pid= dot_pid=
cleanup() {
    for pid in "$pebble_pid" "$dns_pid" "$dot_pid"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    done
    if [[ -n $container ]]; then docker rm -f "$container" >/dev/null 2>&1 || true; fi
    sudo rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'rc=$?; echo "Fresh failed at run.sh:$LINENO after $((SECONDS - started))s (exit $rc)" >&2' ERR

rootfs=${LITE_ROOTFS_CACHE:-"$work/rootfs.tar"}
if [[ ! -s $rootfs ]]; then
    docker build --build-arg "DISTRO=$distro" -t lite-rootfs -f tests/fresh/rootfs.Dockerfile .
    container=$(docker create lite-rootfs)
    mkdir -p "$(dirname "$rootfs")"
    docker export "$container" -o "$rootfs.tmp"
    mv "$rootfs.tmp" "$rootfs"
fi
mkdir "$work/root"
phase_started=$SECONDS
sudo tar -xf "$rootfs" -C "$work/root"
printf 'Rootfs preparation duration: %ss\n' "$((SECONDS - phase_started))"
phase_started=$SECONDS
kernel=$(find /boot -maxdepth 1 -name 'vmlinuz-*-generic' -type f | sort -V | tail -1)
version=${kernel##*/vmlinuz-}
test -n "$version"
if [[ -n ${LITE_KERNEL_CACHE:-} ]]; then
kernel_inputs=$( {
    sha256sum "$kernel"
    find "/lib/modules/$version" /etc/initramfs-tools -type f -printf '%p %s %T@\n' | sort
} | sha256sum | cut -d' ' -f1)
tools_id=${LITE_TOOLS_IMAGE_ID:-unknown}
cache=$LITE_KERNEL_CACHE
kernel_key=$(printf '%s\n%s\n%s\n' "$tools_id" "$version" "$kernel_inputs" | sha256sum | cut -c1-24)
mkdir -p "$cache"
kernel_cache="$cache/$kernel_key"
exec 8>"$cache/$kernel_key.lock"
flock 8
if [[ -s $kernel_cache/kernel && -s $kernel_cache/initrd ]]; then
    cp "$kernel_cache/kernel" "$work/kernel"
    cp "$kernel_cache/initrd" "$work/initrd"
    printf 'Kernel cache: HIT (%s)\n' "$kernel_key"
else
    cache_tmp=$(mktemp -d "$cache/$kernel_key.XXXXXX")
    mkinitramfs -o "$cache_tmp/initrd" "$version"
    cp "$kernel" "$cache_tmp/kernel"
    chmod 0444 "$cache_tmp/initrd" "$cache_tmp/kernel"
    if [[ -d $kernel_cache ]]; then rm -rf "$kernel_cache"; fi
    mv "$cache_tmp" "$kernel_cache"
    cp "$kernel_cache/kernel" "$work/kernel"
    cp "$kernel_cache/initrd" "$work/initrd"
    printf 'Kernel cache: MISS (%s)\n' "$kernel_key"
fi
exec 8>&-
chmod 0644 "$work/initrd" "$work/kernel"
else
    sudo mkinitramfs -o "$work/initrd" "$version"
    sudo cp "$kernel" "$work/kernel"
    sudo chmod 0644 "$work/initrd" "$work/kernel"
fi
printf 'Kernel preparation duration: %ss\n' "$((SECONDS - phase_started))"
ssh-keygen -q -t ed25519 -N '' -f "$work/ssh"
mkdir "$work/pebble"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout "$work/pebble/acme.key" \
    -out "$work/pebble/acme.crt" -subj /CN=10.0.2.2 -addext 'subjectAltName=IP:10.0.2.2' >/dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout "$work/dot.key" \
    -out "$work/dot.crt" -subj /CN=one.one.one.one \
    -addext 'subjectAltName=DNS:one.one.one.one,DNS:dns.google' \
    -addext 'basicConstraints=critical,CA:TRUE' >/dev/null 2>&1
python3 tests/fresh/fixtures.py --tls "$work/dot.crt" "$work/dot.key" > "$work/dot.private.log" 2>&1 &
dot_pid=$!
pebble_dir=$work/pebble
pebble_version=v2.10.1
pebble_sha=4f2fcb5bca8c85c9cf73ad140fccfc0d2be40bd81ab99879c79b7b8a0b4f70ed
if [[ -n ${LITE_FIXTURE_CACHE:-} && -s $LITE_FIXTURE_CACHE/pebble.tar.gz ]]; then
    cp "$LITE_FIXTURE_CACHE/pebble.tar.gz" "$pebble_dir/archive"
else
    curl -q -fsSL --retry 3 --connect-timeout 15 --max-time 180 \
        "https://github.com/letsencrypt/pebble/releases/download/$pebble_version/pebble-linux-amd64.tar.gz" \
        -o "$pebble_dir/archive"
fi
printf '%s  %s\n' "$pebble_sha" "$pebble_dir/archive" | sha256sum --check
tar -xOf "$pebble_dir/archive" pebble-linux-amd64/linux/amd64/pebble > "$pebble_dir/pebble"
chmod 0700 "$pebble_dir/pebble"
cat > "$pebble_dir/pebble.json" <<PEBBLE
{"pebble":{"listenAddress":"0.0.0.0:14000","managementListenAddress":"127.0.0.1:15000",
"certificate":"$pebble_dir/acme.crt","privateKey":"$pebble_dir/acme.key","httpPort":18080,"tlsPort":18443,"retryAfter":{"authz":1,"order":1}}}
PEBBLE
python3 tests/fresh/fixtures.py > "$work/dns.private.log" 2>&1 &
dns_pid=$!
env -u PEBBLE_VA_ALWAYS_VALID PEBBLE_VA_NOSLEEP=1 PEBBLE_AUTHZREUSE=0 PEBBLE_WFE_NONCEREJECT=0 \
    "$pebble_dir/pebble" -config "$pebble_dir/pebble.json" -dnsserver 127.0.0.1:1053 \
    > "$work/pebble.private.log" 2>&1 &
pebble_pid=$!
for port in 14000 15000; do
    endpoint=dir
    output=/dev/null
    if [[ $port == 15000 ]]; then endpoint=roots/0; output=$work/issuer.crt; fi
    curl -fsS --noproxy '*' --cacert "$pebble_dir/acme.crt" --retry 10 --retry-connrefused --retry-max-time 20 \
        --connect-timeout 2 --max-time 5 --connect-to "10.0.2.2:$port:127.0.0.1:$port" "https://10.0.2.2:$port/$endpoint" -o "$output"
done
kill -0 "$dns_pid"
kill -0 "$pebble_pid"
kill -0 "$dot_pid"
if [[ $profile == both ]]; then
    if [[ -n ${LITE_FIXTURE_CACHE:-} && -s $LITE_FIXTURE_CACHE/mihomo.gz ]]; then
        cp "$LITE_FIXTURE_CACHE/mihomo.gz" "$work/mihomo.gz"
    else
        curl -q -fsSL --connect-timeout 15 --max-time 180 \
            'https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/mihomo-linux-amd64-compatible-v1.19.34.gz' \
            -o "$work/mihomo.gz"
    fi
    printf '%s  %s\n' '2763f5b414527f7baf6dc57e3f82f3ab561eedf34bfd7c2f2cde1f7e592efe06' "$work/mihomo.gz" | sha256sum --check
    gzip -dc "$work/mihomo.gz" > "$work/mihomo"
    chmod 0700 "$work/mihomo"
fi

python3 tools/xray_pin.py current > "$work/expected-xray.json"
sudo bash -s -- "$work" "$workspace" "$version" "${LITE_LOCAL_SOURCE_DIR:-}" "$sha" "${LITE_PREVIOUS_XRAY:-}" <<'ROOT'
set -euo pipefail
work=$1 workspace=$2 version=$3 local_source=$4 sha=$5 previous_xray=$6
root=$work/root
rm -f "$root"/{.dockerenv,usr/sbin/policy-rc.d,etc/apt/apt.conf.d/docker-clean,etc/apt/apt.conf.d/docker-disable-periodic-update}
mkdir -p "$root"/{root/lite,etc/systemd/network,etc/systemd/system/multi-user.target.wants,etc/letsencrypt,etc/ssh/sshd_config.d,usr/lib/modules,usr/local/share/ca-certificates}
cp -a "/lib/modules/$version" "$root/usr/lib/modules/"
cp "$workspace/xray-latest.sh" "$workspace/tests/fresh/probe.py" "$workspace/tests/fresh/fixtures.py" "$work/issuer.crt" "$root/root/lite/"
cp "$work/pebble/acme.crt" "$root/usr/local/share/ca-certificates/lite-acme.crt"
cp "$work/issuer.crt" "$root/usr/local/share/ca-certificates/lite-issuer.crt"
cp "$work/dot.crt" "$root/usr/local/share/ca-certificates/lite-dot.crt"
if [[ -n $local_source ]]; then
    cp "$local_source/source.tar.gz" "$root/root/lite/source.tar.gz"
    printf '%s\n' "$sha" > "$root/root/lite/source.sha"
    cat > "$root/usr/local/bin/curl" <<'LOCAL_CURL'
#!/bin/sh
sha=$(cat /root/lite/source.sha)
url= output= previous=
for arg do
    if [ "$previous" = -o ]; then output=$arg; fi
    case $arg in https://codeload.github.com/xPROMSx/Xray-Auto-Lite/tar.gz/*) url=$arg ;; esac
    previous=$arg
done
if [ "$url" = "https://codeload.github.com/xPROMSx/Xray-Auto-Lite/tar.gz/$sha" ] && [ -n "$output" ]; then
    cp /root/lite/source.tar.gz "$output"
else
    exec /usr/bin/curl "$@"
fi
LOCAL_CURL
    chmod 0755 "$root/usr/local/bin/curl"
fi
cp "$work/expected-xray.json" "$root/root/lite/expected-xray.json"
if [[ -s $previous_xray ]]; then cp "$previous_xray" "$root/root/lite/previous-xray.json"; fi
if [[ -f $work/mihomo ]]; then cp "$work/mihomo" "$root/root/lite/mihomo"; fi
install -d -m 0700 "$root/root/.ssh"
install -m 0600 "$work/ssh.pub" "$root/root/.ssh/authorized_keys"
printf 'PermitRootLogin prohibit-password\nPort 2222\n' > "$root/etc/ssh/sshd_config.d/lite.conf"
printf 'server = https://10.0.2.2:14000/dir\n' > "$root/etc/letsencrypt/cli.ini"
printf 'lite-fresh\n' > "$root/etc/hostname"
printf '127.0.0.1 reality.lite.example xhttp.lite.example\n' >> "$root/etc/hosts"
printf '/dev/vda / ext4 defaults 0 1\n' > "$root/etc/fstab"
printf 'nameserver 10.0.2.3\n' > "$root/etc/lite-resolv.conf"
ln -sf lite-resolv.conf "$root/etc/resolv.conf"
printf '[Match]\nName=eth0\n[Network]\nDHCP=no\nAddress=10.0.2.15/24\nGateway=10.0.2.2\n' \
    > "$root/etc/systemd/network/10-lite.network"
for unit in systemd-networkd ssh; do
    ln -sf "/usr/lib/systemd/system/$unit.service" "$root/etc/systemd/system/multi-user.target.wants/$unit.service"
done
cat > "$root/etc/systemd/system/lite-dot-fixture.service" <<'UNIT'
[Unit]
Description=Route test DoT connections to the runner fixture
DefaultDependencies=no
Before=systemd-resolved.service
[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for ip in 1.1.1.1 1.0.0.1 8.8.8.8 8.8.4.4; do iptables -t nat -A OUTPUT -p tcp -d "$ip" --dport 853 -j DNAT --to-destination 10.0.2.2:1853; done'
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
UNIT
ln -sf /etc/systemd/system/lite-dot-fixture.service "$root/etc/systemd/system/multi-user.target.wants/lite-dot-fixture.service"
ssh-keygen -A -f "$root" >/dev/null
truncate -s 8G "$work/disk.raw"
mkfs.ext4 -q -F -d "$root" "$work/disk.raw"
chmod 0666 "$work/disk.raw"
ROOT
printf 'Preparation duration: %ss\n' "$((SECONDS - work_started))"
python3 tests/fresh/acceptance.py "$work" "$sha" "$profile" "$mode"
