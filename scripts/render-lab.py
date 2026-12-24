#!/usr/bin/env python3
"""Render libvirt XML, sushy-tools config, and OpenShift/ocp-metal-ui inventory."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import jinja2
import yaml

MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
# Names become file names, virsh arguments, and glob patterns, so keep them strict.
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
SERIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
NIC_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,14}$")
VALID_BOOT_MODES = ("uefi", "bios")
VALID_NETWORK_MODES = ("isolated", "nat")
VALID_ROLES = ("master", "worker")
AUTH_MODES = ("auto", "true", "false")
OPTIONS_FILE = ".lab-options.json"

# Known OVMF firmware pairs (code, vars), checked in order when paths.ovmf_auto is true.
OVMF_CANDIDATES = (
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/qemu/ovmf-x86_64-code.bin", "/usr/share/qemu/ovmf-x86_64-vars.bin"),
)


def validate_name(kind: str, value: str) -> str:
    if not NAME_RE.match(value):
        raise ValueError(
            f"Invalid {kind} {value!r}: must match {NAME_RE.pattern} "
            "(letters, digits, '_', '.', '-'; no '/', no '..' path components)"
        )
    if ".." in value:
        raise ValueError(f"Invalid {kind} {value!r}: '..' is not allowed")
    return value


def resolve_ovmf(paths: dict[str, Any], quiet: bool = False) -> None:
    """Pick the first installed OVMF pair when paths.ovmf_auto is true (S11)."""
    if not paths.get("ovmf_auto", False):
        return
    configured = (paths["ovmf_code"], paths["ovmf_vars"])
    if all(os.path.isfile(p) for p in configured):
        return
    for code, varsf in OVMF_CANDIDATES:
        if os.path.isfile(code) and os.path.isfile(varsf):
            if (code, varsf) != configured and not quiet:
                print(
                    f"NOTE: configured OVMF {configured[0]} not found; using {code} / {varsf}",
                    file=sys.stderr,
                )
            paths["ovmf_code"], paths["ovmf_vars"] = code, varsf
            return
    if not quiet:
        print(
            "WARNING: no OVMF firmware found on this host; keeping configured paths "
        f"{configured[0]} / {configured[1]}. UEFI nodes need OVMF installed.",
        file=sys.stderr,
    )


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_config(config_path: Path) -> dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Config {config_path} must be a YAML mapping")
    return data


def validate_and_resolve(
    raw: dict[str, Any],
    *,
    profile: str | None = None,
    boot_mode_override: str | None = None,
    network_mode_override: str | None = None,
    sushy_bind_override: str | None = None,
    disk_dir_override: str | None = None,
    nvram_dir_override: str | None = None,
    boot_modes_from: Path | None = None,
    allow_all_interfaces: bool = False,
    quiet: bool = False,
    output_dir: Path,
) -> dict[str, Any]:
    cluster = dict(raw["cluster"])
    network = dict(raw["network"])
    paths = dict(raw["paths"])
    sushy = dict(raw["sushy"])
    profiles = raw["profiles"]

    if network_mode_override is not None:
        network["mode"] = network_mode_override
    if network["mode"] not in VALID_NETWORK_MODES:
        raise ValueError(
            f"Invalid network.mode {network['mode']!r}; expected one of {VALID_NETWORK_MODES}"
        )

    if sushy_bind_override is not None:
        sushy["listen_ip"] = sushy_bind_override
    listen_ip = ipaddress.ip_address(str(sushy["listen_ip"]))
    sushy["listen_ip"] = str(listen_ip)

    # S3: wildcard binds expose the BMC on every host interface.
    if listen_ip.is_unspecified and not allow_all_interfaces:
        raise ValueError(
            f"Refusing sushy listen address {listen_ip}: binding all interfaces exposes the "
            "Redfish BMC beyond the lab. Use 127.0.0.1 or the lab bridge address, or pass "
            "--allow-all-interfaces if you really need it."
        )

    auth_mode = str(sushy.get("auth_enabled", "auto")).lower()
    if auth_mode in ("1", "yes", "on"):
        auth_mode = "true"
    if auth_mode in ("0", "no", "off"):
        auth_mode = "false"
    if auth_mode not in AUTH_MODES:
        raise ValueError(f"Invalid sushy.auth_enabled {auth_mode!r}; expected auto, true, or false")
    auth_file = str(sushy.get("auth_file", ""))
    if auth_mode == "auto":
        auth_on = bool(auth_file) and os.path.isfile(auth_file)
    else:
        auth_on = auth_mode == "true"
    sushy["auth_enabled"] = auth_on
    sushy["auth_file_container"] = "/etc/sushy-emulator/htpasswd"

    allow_unauth = bool(sushy.get("allow_unauthenticated", False))
    if not listen_ip.is_loopback and not auth_on:
        msg = (
            f"sushy-emulator would listen on non-loopback {listen_ip} WITHOUT authentication; "
            "any lab VM could control every allowed libvirt domain."
        )
        if not allow_unauth:
            raise ValueError(
                msg + " Create the htpasswd file (sushy.auth_file), set sushy.auth_enabled: true, "
                "bind 127.0.0.1, or set sushy.allow_unauthenticated: true for an isolated lab."
            )
        print("WARNING: " + msg + " (allowed by sushy.allow_unauthenticated)", file=sys.stderr)
    if auth_mode == "true" and auth_file and not os.path.isfile(auth_file):
        print(
            f"WARNING: sushy.auth_enabled is true but {auth_file} does not exist yet; "
            "create it before starting sushy-emulator.",
            file=sys.stderr,
        )

    if disk_dir_override is not None:
        paths["disk_dir"] = disk_dir_override
    if nvram_dir_override is not None:
        paths["nvram_dir"] = nvram_dir_override
    # S2: default NVRAM location is libvirt's own directory.
    paths.setdefault("nvram_dir", "/var/lib/libvirt/qemu/nvram")
    paths["nvram_custom_dir"] = bool(paths.get("nvram_custom_dir", False)) or (
        nvram_dir_override is not None
    )
    paths.setdefault("ovmf_vars_secboot", paths["ovmf_vars"])
    resolve_ovmf(paths, quiet=quiet)

    net_obj = ipaddress.ip_network(network["cidr"], strict=True)
    gw_ip = ipaddress.ip_address(network["gateway"])
    if gw_ip not in net_obj:
        raise ValueError(f"Gateway {gw_ip} is outside network CIDR {net_obj}")
    # N1: netmask and prefix always come from the CIDR.
    if "netmask" in network and str(network["netmask"]) != str(net_obj.netmask):
        raise ValueError(
            f"network.netmask {network['netmask']} does not match CIDR {net_obj} "
            f"(expected {net_obj.netmask})"
        )
    network["netmask"] = str(net_obj.netmask)
    network["prefix_length"] = int(net_obj.prefixlen)
    validate_name("network.name", str(network["name"]))

    # Validate network UUID and bridge MAC
    uuid.UUID(network["uuid"])
    if not MAC_RE.match(network["bridge_mac"]):
        raise ValueError(f"Invalid bridge MAC: {network['bridge_mac']!r}")

    chosen_profile = profile or raw.get("default_profile", "lightweight")
    if chosen_profile not in profiles:
        raise ValueError(
            f"Unknown profile {chosen_profile!r}; available: {sorted(profiles.keys())}"
        )
    prof = profiles[chosen_profile]

    default_boot_mode = raw.get("default_boot_mode", "uefi")
    recorded_boot_modes: dict[str, str] = {}
    if boot_modes_from is not None and boot_mode_override is None:
        try:
            recorded = json.loads(Path(boot_modes_from).read_text(encoding="utf-8"))
            recorded_boot_modes = dict(recorded.get("boot_modes") or {})
        except (OSError, ValueError, AttributeError) as exc:
            raise ValueError(f"Cannot read recorded boot modes from {boot_modes_from}: {exc}") from exc
    if boot_mode_override is not None:
        if boot_mode_override not in VALID_BOOT_MODES:
            raise ValueError(
                f"Invalid --boot-mode {boot_mode_override!r}; expected one of {VALID_BOOT_MODES}"
            )

    seen_names: set[str] = set()
    seen_macs: set[str] = {network["bridge_mac"].lower()}
    seen_uuids: set[str] = {str(uuid.UUID(network["uuid"]))}
    seen_ips: set[str] = {str(gw_ip)}

    resolved_nodes: list[dict[str, Any]] = []
    for raw_node in raw["nodes"]:
        node = dict(raw_node)
        name = validate_name("node name", str(node["name"]))
        node["name"] = name
        if name in seen_names:
            raise ValueError(f"Duplicate node name: {name!r}")
        seen_names.add(name)

        role = str(node.get("role", "master"))
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid role {role!r} on node {name!r}")
        node["role"] = role

        parsed_uuid = str(uuid.UUID(str(node["uuid"])))
        if parsed_uuid in seen_uuids:
            raise ValueError(f"Duplicate UUID {parsed_uuid} on node {name!r}")
        seen_uuids.add(parsed_uuid)
        node["uuid"] = parsed_uuid

        mac = str(node["mac"]).lower()
        if not MAC_RE.match(mac):
            raise ValueError(f"Invalid MAC {mac!r} on node {name!r}")
        if mac in seen_macs:
            raise ValueError(f"Duplicate MAC {mac!r} on node {name!r}")
        seen_macs.add(mac)
        node["mac"] = mac

        ip_obj = ipaddress.ip_address(str(node["ip"]))
        if ip_obj not in net_obj:
            raise ValueError(f"Node {name!r} IP {ip_obj} is outside {net_obj}")
        if str(ip_obj) in seen_ips:
            raise ValueError(f"Duplicate IP {ip_obj} on node {name!r}")
        seen_ips.add(str(ip_obj))
        node["ip"] = str(ip_obj)

        node_boot_mode = (
            boot_mode_override
            or recorded_boot_modes.get(name)
            or str(node.get("boot_mode", default_boot_mode))
        )
        if node_boot_mode not in VALID_BOOT_MODES:
            raise ValueError(
                f"Invalid boot_mode {node_boot_mode!r} on node {name!r}; expected {VALID_BOOT_MODES}"
            )
        node["boot_mode"] = node_boot_mode

        node["vcpu"] = int(node.get("vcpu", prof["vcpu"]))
        node["memory_mib"] = int(node.get("memory_mib", prof["memory_mib"]))
        node["disk_gib"] = int(node.get("disk_gib", prof["disk_gib"]))
        node["root_device"] = str(node.get("root_device", "/dev/vda"))
        # NIC name inside the guest as seen by the agent installer. Default is the
        # typical virtio name on q35; override per node or with cluster.nic_name.
        nic_name = str(node.get("nic_name", cluster.get("nic_name", "enp1s0")))
        if not NIC_NAME_RE.match(nic_name):
            raise ValueError(f"Invalid nic_name {nic_name!r} on node {name!r}")
        node["nic_name"] = nic_name
        serial = str(node.get("serial", name))
        if not SERIAL_RE.match(serial):
            raise ValueError(f"Invalid serial {serial!r} on node {name!r}")
        node["serial"] = serial

        resolved_nodes.append(node)

    if not resolved_nodes:
        raise ValueError("Config must define at least one node")

    sushy["restrict_to_lab_nodes"] = bool(sushy.get("restrict_to_lab_nodes", True))
    sushy.setdefault("executable", "/usr/local/bin/sushy-emulator")
    sushy.setdefault("service_user", "")
    sushy.setdefault("service_group", "libvirt")

    return {
        "cluster": cluster,
        "network": network,
        "paths": paths,
        "sushy": sushy,
        "profile": chosen_profile,
        "boot_mode_override": boot_mode_override,
        "nodes": resolved_nodes,
        "output_dir": str(output_dir.resolve()),
    }


def render_all(context: dict[str, Any], root: Path, output_dir: Path) -> list[Path]:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(root)),
        # Escape values in XML output; YAML/JSON/conf templates use explicit filters.
        autoescape=jinja2.select_autoescape(
            enabled_extensions=("xml.j2",), default_for_string=False, default=False
        ),
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        undefined=jinja2.StrictUndefined,
    )

    written: list[Path] = []

    def _write(template_rel: str, dest_rel: str, extra: dict[str, Any] | None = None) -> Path:
        tmpl = env.get_template(template_rel)
        render_ctx = dict(context)
        if extra:
            render_ctx.update(extra)
        rendered = tmpl.render(**render_ctx)
        dest = output_dir / dest_rel
        root_resolved = output_dir.resolve()
        if not dest.resolve().is_relative_to(root_resolved):
            raise ValueError(f"Refusing to write outside output directory: {dest}")
        if dest.suffix == ".xml":
            ET.fromstring(rendered)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rendered, encoding="utf-8")
        written.append(dest)
        return dest

    net_name = context["network"]["name"]
    _write("libvirt/networks/ocp-pxe.xml.j2", f"libvirt/network-{net_name}.xml")

    for node in context["nodes"]:
        _write(
            "libvirt/domains/baremetal-node.xml.j2",
            f"libvirt/domains/{node['name']}.xml",
            extra={"node": node},
        )

    _write("sushy/sushy-emulator.conf.j2", "sushy/sushy-emulator.conf")
    _write("sushy/sushy-emulator.service.j2", "sushy/sushy-emulator.service")
    _write("templates/ocp-metal-ui-inventory.json.j2", "inventory/ocp-metal-ui-inventory.json")
    _write("templates/agent-config.yaml.j2", "inventory/agent-config.yaml")
    _write("templates/install-config.yaml.j2", "inventory/install-config.yaml")

    # Record the resolved choices so lab-reset/lab-down reuse them (S6).
    options = {
        "profile": context["profile"],
        "network_mode": context["network"]["mode"],
        "sushy_bind": context["sushy"]["listen_ip"],
        "sushy_port": context["sushy"]["listen_port"],
        "sushy_auth_enabled": context["sushy"]["auth_enabled"],
        "sushy_auth_file": context["sushy"].get("auth_file", ""),
        "boot_modes": {n["name"]: n["boot_mode"] for n in context["nodes"]},
        "boot_mode_override": context.get("boot_mode_override"),
        "disk_dir": context["paths"]["disk_dir"],
        "nvram_dir": context["paths"]["nvram_dir"],
        "network_name": context["network"]["name"],
        "network_uuid": context["network"]["uuid"],
    }
    opt_path = output_dir / OPTIONS_FILE
    opt_path.write_text(json.dumps(options, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    written.append(opt_path)

    return written


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    root = repo_root()
    parser = argparse.ArgumentParser(
        description="Render libvirt XML, sushy-tools config, and OpenShift inventory files."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=root / "config" / "nodes.yml",
        help="Path to nodes.yml configuration file",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=root / "generated",
        help="Directory where rendered artifacts will be written",
    )
    parser.add_argument(
        "--profile",
        choices=["lightweight", "ocp-full"],
        default=None,
        help="Hardware sizing profile override",
    )
    parser.add_argument(
        "--boot-mode",
        choices=list(VALID_BOOT_MODES),
        default=None,
        help="Firmware boot mode override for all nodes (uefi or bios)",
    )
    parser.add_argument(
        "--boot-modes-from",
        type=Path,
        default=None,
        help="Reuse per-node boot modes recorded in a previous .lab-options.json "
        "(ignored when --boot-mode is given)",
    )
    parser.add_argument(
        "--network-mode",
        choices=list(VALID_NETWORK_MODES),
        default=None,
        help="Libvirt network forwarding mode override (isolated or nat)",
    )
    parser.add_argument(
        "--sushy-bind",
        default=None,
        help="Override sushy-emulator listen IP (e.g., 192.0.2.1 or 127.0.0.1)",
    )
    parser.add_argument(
        "--disk-dir",
        default=None,
        help="Override host directory for qcow2 disk images",
    )
    parser.add_argument(
        "--nvram-dir",
        default=None,
        help="Store per-VM UEFI NVRAM files in this custom directory instead of "
        "libvirt's default /var/lib/libvirt/qemu/nvram",
    )
    parser.add_argument(
        "--allow-all-interfaces",
        action="store_true",
        help="Allow binding sushy-emulator to 0.0.0.0 or :: (not recommended)",
    )
    parser.add_argument(
        "--print-options",
        action="store_true",
        help="Validate and print resolved lab options as JSON without writing any files",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = repo_root()
    try:
        return _main(args, root)
    except (ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _main(args: argparse.Namespace, root: Path) -> int:
    raw = load_config(args.config)
    ctx = validate_and_resolve(
        raw,
        profile=args.profile,
        boot_mode_override=args.boot_mode,
        boot_modes_from=args.boot_modes_from,
        network_mode_override=args.network_mode,
        sushy_bind_override=args.sushy_bind,
        disk_dir_override=args.disk_dir,
        nvram_dir_override=args.nvram_dir,
        allow_all_interfaces=args.allow_all_interfaces,
        quiet=args.print_options,
        output_dir=args.output_dir,
    )
    if args.print_options:
        summary = {
            "profile": ctx["profile"],
            "network_mode": ctx["network"]["mode"],
            "network_name": ctx["network"]["name"],
            "network_uuid": ctx["network"]["uuid"],
            "sushy_bind": ctx["sushy"]["listen_ip"],
            "sushy_port": ctx["sushy"]["listen_port"],
            "sushy_auth_enabled": ctx["sushy"]["auth_enabled"],
            "sushy_auth_file": ctx["sushy"].get("auth_file", ""),
            "disk_dir": ctx["paths"]["disk_dir"],
            "nvram_dir": ctx["paths"]["nvram_dir"],
            "nodes": [
                {
                    "name": n["name"],
                    "uuid": n["uuid"],
                    "boot_mode": n["boot_mode"],
                    "disk_gib": n["disk_gib"],
                }
                for n in ctx["nodes"]
            ],
        }
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    written = render_all(ctx, root, args.output_dir)
    print(
        f"Rendered {len(written)} files into {args.output_dir} "
        f"(profile={ctx['profile']}, network={ctx['network']['mode']}, "
        f"nodes={len(ctx['nodes'])})"
    )
    for path in written:
        print(f"  - {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
