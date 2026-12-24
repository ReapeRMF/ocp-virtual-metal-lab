# ocp-virtual-metal-lab

A self-contained, public-safe **Virtual Bare-Metal Lab-in-a-Box** using **QEMU/KVM**, **libvirt**, and **`sushy-tools`** (Redfish Virtual BMC) to simulate a 3-node bare-metal OpenShift cluster on a single Linux host or laptop.

Designed to integrate cleanly with:
- **`ocp-airgap`** (`hw_discovery` / `hw_collector`, DHCP/TFTP/iPXE/IPA discovery)
- **`ocp-metal-ui`** (Redfish BMC inventory, hardware inspection intake, and install generation)
- **OpenShift Bare-Metal IPI & Agent-based Installer** (`install-config.yaml`, `agent-config.yaml`)

> **Prototype status:** this is a prototype that has **not been booted on a real KVM/libvirt host yet**. Rendering, XML structure, dry-runs, and lifecycle logic (against a mock `virsh`) are covered by the local test suite, but domain start, PXE boot, UEFI NVRAM handling, and Redfish power/boot control still need a first run on a KVM host. See [Prototype status and known limitations](#prototype-status-and-known-limitations).

All addresses use **RFC 5737** (`192.0.2.0/24`), locally administered QEMU MACs (`52:54:00:aa:bb:01..03`), and `example.internal` placeholder names.

---

## New to Git or Linux? Start here

This section assumes you have never used Git or the Linux command line. You need a Linux computer (Fedora, RHEL, CentOS Stream, or Ubuntu/Debian) that supports virtual machines (KVM). A "terminal" is the window where you type commands. Copy one command at a time, press Enter, and wait for it to finish.

**BMCs are optional. Both paths work.** The pipeline boots nodes through working iLO/iDRAC Redfish BMCs, or through the `sushy-tools` virtual Redfish BMC in this lab.
Without BMCs, leave the BMC fields blank and boot the nodes through PXE/iPXE or a USB ISO (`agent.x86_64.iso`); see the [Field Handbook](https://github.com/ReapeRMF/ocp-airgap/blob/main/docs/FIELD_HANDBOOK.md#no-working-ilo--idrac-manual--pxe-only-path).

**Step 1: Get the files onto your computer.**

- **Without Git (easiest):** on this GitHub page, click the green **Code** button, then click **Download ZIP**. Then open a terminal in the folder where the ZIP was saved (usually `Downloads`) and unzip it:
  ```bash
  cd ~/Downloads
  unzip ocp-virtual-metal-lab-main.zip
  cd ocp-virtual-metal-lab-main
  ```
- **With Git:** clone the repository and enter it:
  ```bash
  git clone https://github.com/ReapeRMF/ocp-virtual-metal-lab.git
  cd ocp-virtual-metal-lab
  ```

**Step 2: Check that your computer has what the lab needs.**
```bash
make check
```
This lists each requirement as `[ok]` or `[missing]`. If something is missing, install it with the commands in [Prerequisites](#prerequisites). If `make` itself is missing, install it first (`sudo dnf install make` or `sudo apt-get install make`).

**Step 3: Create the lab definition files (nothing is started yet).**
```bash
make render
```
This writes the virtual network, the three virtual machines, the Redfish BMC settings, and the inventory files into the `generated/` folder. You can open them and look; nothing on your computer is changed outside that folder.

**Step 4: Start the lab.**
```bash
make up
```
This creates the isolated network `virbr-ocp-pxe`, creates blank disks for `control-0`, `control-1`, and `control-2`, registers the three virtual machines, and starts the Redfish BMC. Check what is running with:
```bash
make status
```

**Step 5: Start over whenever you want a clean lab.**
```bash
make reset
```
This wipes the three virtual disks and their UEFI settings and puts every machine back to "boot from the network (PXE) first". The boot mode (UEFI or BIOS), network mode, and BMC address you used before are kept.

**Step 6: Shut the lab down.**
```bash
make down          # stop and remove the virtual machines and the BMC
make down PURGE=1  # also delete the disks and the lab network
```

If you only want to see what a command would do, add nothing and use the `--dry-run` option on the scripts, for example `./scripts/lab-up.sh --dry-run`. Dry-run never changes anything.

> **Before you rely on it:** this is a prototype that has **not been booted on a real KVM/libvirt host yet**. See [Prototype status and known limitations](#prototype-status-and-known-limitations).

## How these repos fit together

| Repository | What it does |
| --- | --- |
| [ReapeRMF/btb-public](https://github.com/ReapeRMF/btb-public) | Public, sanitized bastion/builder Ansible automation (site-overlay architecture): builds the offline bastion media and runs the OpenShift installer roles. |
| [ReapeRMF/ocp-airgap](https://github.com/ReapeRMF/ocp-airgap) | PXE discovery, hardware collector, preflight/status (`reapermf.ocp_discovery` Ansible collection), and the beginner Field Handbook (`docs/FIELD_HANDBOOK.md`) |
| [ReapeRMF/ocp-metal-ui](https://github.com/ReapeRMF/ocp-metal-ui) | Web UI and PostgreSQL single source of truth for discovered hardware and install jobs |
| [ReapeRMF/ocp-bastion-bootc](https://github.com/ReapeRMF/ocp-bastion-bootc) | Image Mode (`bootc`) + Podman Quadlets air-gapped bastion prototype |
| [ReapeRMF/ocp-virtual-metal-lab](https://github.com/ReapeRMF/ocp-virtual-metal-lab) | This repo: Virtual Bare-Metal Lab-in-a-Box (QEMU/KVM + `sushy-tools` Redfish + isolated PXE bridge) |

---

## Architecture

```text
Host / Bastion (192.0.2.1 on virbr-ocp-pxe)
├── ocp-airgap bastion services (dnsmasq DHCP/TFTP/iPXE, HTTP IPA, hw_collector :5000)
├── ocp-metal-ui (HTTPS UI + PostgreSQL ocp-metal-ui-db 127.0.0.1:5433)
└── sushy-emulator (Redfish Virtual BMC on 127.0.0.1:8000 by default -> qemu:///system)
        │
        │  Redfish power / boot-device / virtual-media control
        ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  libvirt isolated bridge: virbr-ocp-pxe (192.0.2.0/24, NO libvirt DHCP) │
└───────┬──────────────────────────┬──────────────────────────┬───────────┘
        │ 52:54:00:aa:bb:01        │ 52:54:00:aa:bb:02        │ 52:54:00:aa:bb:03
        ▼                          ▼                          ▼
 ┌─────────────┐            ┌─────────────┐            ┌─────────────┐
 │  control-0  │            │  control-1  │            │  control-2  │
 │ 192.0.2.21  │            │ 192.0.2.22  │            │ 192.0.2.23  │
 │ UEFI / BIOS │            │ UEFI / BIOS │            │ UEFI / BIOS │
 │ PXE -> HD   │            │ PXE -> HD   │            │ PXE -> HD   │
 └─────────────┘            └─────────────┘            └─────────────┘
```

### Key Design Choices
- **No libvirt built-in DHCP:** `libvirt/networks/ocp-pxe.xml.j2` intentionally omits any DHCP server block so your bastion's `dnsmasq` / `ocp-airgap` PXE stack owns DHCP, TFTP, and iPXE without conflicts.
- **Deterministic Hardware Identity:** Each virtual node gets a fixed RFC 4122 UUID, SMBIOS serial number (`VM-CTRL-00..02`), and locally-administered MAC so `hw_discovery` and `ocp-metal-ui` see consistent identities across wipes and resets.
- **Isolated by Default, Optional NAT:** Default `network.mode: isolated` models a true air-gapped L2/L3 segment. Pass `NETWORK_MODE=nat` if you want outbound host-masqueraded access for online testing.
- **UEFI and BIOS PXE Support:** Switch between OVMF UEFI (`BOOT_MODE=uefi`, default) and Legacy SeaBIOS (`BOOT_MODE=bios`) at render or reset time.

---

## Prerequisites

### Fedora / RHEL 9 / CentOS Stream 9
```bash
sudo dnf install -y \
  qemu-kvm libvirt libvirt-client virt-install edk2-ovmf \
  python3 python3-pyyaml python3-jinja2 podman
sudo systemctl enable --now libvirtd
sudo usermod -aG libvirt "$USER"
```

### Ubuntu / Debian
```bash
sudo apt-get update && sudo apt-get install -y \
  qemu-kvm libvirt-daemon-system libvirt-clients ovmf \
  python3 python3-yaml python3-jinja2 podman
sudo systemctl enable --now libvirtd
sudo usermod -aG libvirt "$USER"
```

> **OVMF paths:** `config/nodes.yml` defaults to the RHEL 9 / Fedora paths (`/usr/share/edk2/ovmf/OVMF_CODE.fd`, `OVMF_VARS.fd`). With `paths.ovmf_auto: true` (default), `render-lab.py` keeps those if installed; otherwise it picks the first installed known pair, including Debian/Ubuntu `/usr/share/OVMF/OVMF_CODE_4M.fd` + `OVMF_VARS_4M.fd`. `make check` prints the pair it found and the matching config lines. Set `ovmf_auto: false` to force the configured paths.

### `sushy-tools` (Redfish Virtual BMC)
Choose either a local Python venv or Podman:
- **Python venv:** `pip install sushy-tools libvirt-python` (installs `sushy-emulator`).
- **Podman container:**
  ```bash
  podman build -t localhost/ocp-virtual-metal-lab-sushy:latest -f sushy/Containerfile.sushy sushy/
  ```
  The image pins its base image by digest and its Python packages to exact versions. `run-sushy-podman.sh` uses `--pull=never`, so on an air-gapped host build the image elsewhere and move it with `podman save` / `podman load`.

Verify prerequisites at any time:
```bash
make check
```

---

## Quick Start

```bash
# 1. Inspect available targets
make help

# 2. Render libvirt XML, sushy-tools config, and OpenShift/ocp-metal-ui inventory
make render

# 3. Bring up the isolated PXE network, 3 virtual bare-metal nodes, and sushy-emulator
make up

# 4. Check network, node, disk, and Redfish BMC status
make status

# 5. Wipe node disks + UEFI NVRAM and reset all nodes to clean PXE-ready state
make reset

# 6. Tear down VMs and sushy-emulator (add PURGE=1 to also delete disks & network)
make down
make down PURGE=1
```

### Dry-Run Mode (No KVM/libvirt Required)
All lifecycle scripts support `--dry-run` for CI or non-KVM hosts. Dry-run is read-only: it renders into a temporary directory that is removed on exit and writes nothing to `generated/`, libvirt, or the disk directories.
```bash
./scripts/lab-up.sh --dry-run
./scripts/lab-reset.sh --dry-run --boot-mode bios
./scripts/lab-down.sh --dry-run --purge
```

---

## Switching Profiles, Boot Modes, and Network Modes

| Variable | Default | Options | Purpose |
| --- | --- | --- | --- |
| `PROFILE` | `lightweight` | `lightweight` (2 vCPU / 4 GiB / 40 GiB), `ocp-full` (4 vCPU / 16 GiB / 120 GiB) | Laptop PXE testing vs full OpenShift install |
| `BOOT_MODE` | `uefi` | `uefi` (OVMF), `bios` (SeaBIOS) | Test both UEFI and Legacy BIOS PXE flows |
| `NETWORK_MODE` | `isolated` | `isolated`, `nat` | Pure air-gapped bridge vs outbound NAT |
| `SUSHY_BIND` | `127.0.0.1` | `127.0.0.1`, `192.0.2.1` (needs Basic Auth) | Redfish BMC bind address |
| `CONFIG` | `config/nodes.yml` | any lab config path | Alternate lab configuration (scripts also accept `--config` / `CONFIG_FILE`) |

`NETWORK_MODE` and `SUSHY_BIND` are passed through only when you set them on the `make` command line. `make reset` and `make status` otherwise reuse the values recorded by the last render in `generated/.lab-options.json`, so a reset keeps the network mode and bind address chosen at `make up`.

The `lightweight` profile is for PXE and discovery testing only and cannot run OpenShift. A real install needs `PROFILE=ocp-full` and enough host RAM (about 48 GiB for three 16 GiB nodes, plus the bastion).

Examples:
```bash
# Test Legacy BIOS PXE discovery on lightweight VMs
make reset BOOT_MODE=bios PROFILE=lightweight

# Render full OpenShift bare-metal sizing with UEFI and loopback Redfish
make render PROFILE=ocp-full BOOT_MODE=uefi SUSHY_BIND=127.0.0.1
```

---

## Connecting `ocp-airgap` and `ocp-metal-ui`

1. **Bind `ocp-airgap` PXE / `dnsmasq` to `virbr-ocp-pxe` (`192.0.2.1`):**
   - Set your `ocp-airgap` bastion IP to `192.0.2.1` and DHCP range to `192.0.2.100–192.0.2.150` (keeping `.21–.23` reserved for static node assignments).
   - Power on a node via `virsh start control-0` or Redfish:
     ```bash
     curl -s http://127.0.0.1:8000/redfish/v1/Systems/11111111-1111-4111-8111-000000000001
     ```
   - The node boots from `network` first, loads the `ocp-airgap` iPXE menu and IPA discovery ramdisk, and POSTs its hardware report (with matching SMBIOS UUID `11111111-1111-4111-8111-000000000001` and MAC `52:54:00:aa:bb:01`) to `hw_collector`.
2. **Lab inventory and OpenShift installer files:**
   - `generated/inventory/ocp-metal-ui-inventory.json` lists all 3 nodes with their deterministic `node_uuid`, `serial_number`, `mac_address`, `ip_address`, and Redfish `bmc_address`. It is a lab inventory (`lab_inventory_version: "1.0"`), **not** a hardware-report 1.0 document, and `ocp-metal-ui` has no import for it today. The normal discovery path still applies: nodes PXE-boot, run discovery, and POST hardware reports to `hw_collector`, which can forward them to `ocp-metal-ui`.
   - `ocp-metal-ui` Redfish BMC profiles require an `https://` base URL. sushy-emulator serves plain HTTP unless `SUSHY_EMULATOR_SSL_CERT` / `SUSHY_EMULATOR_SSL_KEY` are set, so using those profiles needs TLS on sushy (or a TLS proxy). Ironic-based installs can use the HTTP `redfish-virtualmedia+http://` address in `install-config.yaml`.
   - `generated/inventory/agent-config.yaml` and `generated/inventory/install-config.yaml` are pre-populated for the `192.0.2.0/24` lab. Replace the `CHANGE_ME_*` placeholders locally before running an install.
3. **Redfish BMC exposure and Basic Auth:**
   - By default sushy listens on `127.0.0.1:8000`, and `SUSHY_EMULATOR_ALLOWED_INSTANCES` limits it to the lab node UUIDs, so Redfish Systems access to other libvirt domains on the host is denied. Some sushy-tools routes (virtual media, managers, chassis) do not apply this filter, so rely on the loopback bind or Basic Auth for isolation.
   - Binding `192.0.2.1` makes the BMC reachable from every lab VM. Rendering refuses a non-loopback bind without authentication unless you set `sushy.allow_unauthenticated: true` (isolated lab hosts only). `0.0.0.0` and `::` are rejected unless you pass `--allow-all-interfaces`.
   - `sushy.auth_enabled: auto` turns on Basic Auth when `sushy.auth_file` exists. Create the file as described in `sushy/htpasswd.example` (mode 0640), then re-run `make render`. The Podman runner mounts that file read-only.

---

## Prototype status and known limitations

- **Not boot-tested:** no VM has been started from these definitions on a real KVM/libvirt host yet. Lifecycle behaviour was tested with a mock `virsh`.
- **Validation is local only:** there is no CI workflow yet. Run `make test` and `make lint` before sharing changes. Add a workflow (pytest, shellcheck, dry-runs, gitleaks, libvirt RNG validation) when a remote exists.
- **UEFI NVRAM:** domains leave the `<nvram>` path empty so libvirt uses `/var/lib/libvirt/qemu/nvram`, which it labels correctly. A custom directory (`nvram_custom_dir: true`) must be owned by qemu and labelled (for example `restorecon -Rv`).
- **NIC naming:** `agent-config.yaml` uses `cluster.nic_name` (default `enp1s0`, the typical virtio NIC name on q35; a node can override it with its own `nic_name`). Confirm on the first real boot and change the config value if the guest names the NIC differently.
- **Container user:** the sushy container runs as root by default because the system libvirt socket usually requires it. Build with `--build-arg SUSHY_UID=<uid>` and run with `SUSHY_USER=<uid>:<gid>` to drop privileges where the socket allows it.

## Validation & Linting

```bash
make test   # pytest suite: XML, UEFI/BIOS, sushy AST, inventory parity, dry-runs, hygiene
make lint   # bash -n, shellcheck, gitleaks --no-git --redact
```

## License

MIT-0 (see `LICENSE`).
