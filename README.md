# ocp-virtual-metal-lab

A self-contained, public-safe **Virtual Bare-Metal Lab-in-a-Box** using **QEMU/KVM**, **libvirt**, and **`sushy-tools`** (Redfish Virtual BMC) to simulate a 3-node bare-metal OpenShift cluster on a single Linux host or laptop.

Designed to integrate cleanly with:
- **`ocp-airgap`** (`hw_discovery` / `hw_collector`, DHCP/TFTP/iPXE/IPA discovery)
- **`ocp-metal-ui`** (Redfish BMC inventory, hardware inspection intake, and install generation)
- **OpenShift Bare-Metal IPI & Agent-based Installer** (`install-config.yaml`, `agent-config.yaml`)

All addresses use **RFC 5737** (`192.0.2.0/24`), locally administered QEMU MACs (`52:54:00:aa:bb:01..03`), and `example.internal` placeholder names.

---

## Architecture

```text
Host / Bastion (192.0.2.1 on virbr-ocp-pxe)
├── ocp-airgap bastion services (dnsmasq DHCP/TFTP/iPXE, HTTP IPA, hw_collector :5000)
├── ocp-metal-ui (HTTPS UI + PostgreSQL ocp-metal-ui-db 127.0.0.1:5433)
└── sushy-emulator (Redfish Virtual BMC on 192.0.2.1:8000 -> qemu:///system)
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

> **Note for Ubuntu/Debian:** OVMF firmware paths are typically `/usr/share/OVMF/OVMF_CODE_4M.fd` and `/usr/share/OVMF/OVMF_VARS_4M.fd`. Update `paths.ovmf_code` and `paths.ovmf_vars` in `config/nodes.yml` accordingly.

### `sushy-tools` (Redfish Virtual BMC)
Choose either a local Python venv or Podman:
- **Python venv:** `pip install sushy-tools libvirt-python` (installs `sushy-emulator`).
- **Podman container:**
  ```bash
  podman build -t localhost/ocp-virtual-metal-lab-sushy:latest -f sushy/Containerfile.sushy sushy/
  ```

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
All lifecycle scripts support `--dry-run` for CI or non-KVM hosts:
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
| `SUSHY_BIND` | `192.0.2.1` | `192.0.2.1`, `127.0.0.1` | Redfish BMC bind address |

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
     curl -s http://192.0.2.1:8000/redfish/v1/Systems/11111111-1111-4111-8111-000000000001
     ```
   - The node boots from `network` first, loads the `ocp-airgap` iPXE menu and IPA discovery ramdisk, and POSTs its hardware report (with matching SMBIOS UUID `11111111-1111-4111-8111-000000000001` and MAC `52:54:00:aa:bb:01`) to `hw_collector`.
2. **Import Virtual BMC Inventory into `ocp-metal-ui` / OpenShift Installer:**
   - `generated/inventory/ocp-metal-ui-inventory.json` lists all 3 nodes with their deterministic `node_uuid`, `serial_number`, `mac_address`, `ip_address`, and Redfish `bmc_address`.
   - `generated/inventory/agent-config.yaml` and `generated/inventory/install-config.yaml` are pre-populated for the `192.0.2.0/24` lab. Replace the `CHANGE_ME_*` placeholders locally before running an install.
3. **Optional Redfish Basic Auth:**
   - Generate a local htpasswd file (ignored by git):
     ```bash
     htpasswd -B -c sushy/htpasswd lab-admin
     ```
   - Set `sushy.auth_enabled: true` and `sushy.auth_file` in `config/nodes.yml`, then re-run `make render`.

---

## Validation & Linting

```bash
make test   # pytest suite: XML, UEFI/BIOS, sushy AST, inventory parity, dry-runs, hygiene
make lint   # bash -n, shellcheck, gitleaks --no-git --redact
```

## License

MIT-0 (see `LICENSE`).
