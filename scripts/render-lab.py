#!/usr/bin/env python3
"""Render libvirt XML, sushy-tools config, and OpenShift/ocp-metal-ui inventory."""

from __future__ import annotations

import argparse
import ipaddress
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import jinja2
import yaml

MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
VALID_BOOT_MODES = ("uefi", "bios")
VALID_NETWORK_MODES = ("isolated", "nat")
VALID_ROLES = ("master", "worker")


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
    # Validate sushy listen_ip is a valid IP address
    ipaddress.ip_address(sushy["listen_ip"])

    if disk_dir_override is not None:
        paths["disk_dir"] = disk_dir_override
    if nvram_dir_override is not None:
        paths["nvram_dir"] = nvram_dir_override

    net_obj = ipaddress.ip_network(network["cidr"], strict=True)
    gw_ip = ipaddress.ip_address(network["gateway"])
    if gw_ip not in net_obj:
        raise ValueError(f"Gateway {gw_ip} is outside network CIDR {net_obj}")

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
        name = str(node["name"])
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

        node_boot_mode = boot_mode_override or str(node.get("boot_mode", default_boot_mode))
        if node_boot_mode not in VALID_BOOT_MODES:
            raise ValueError(
                f"Invalid boot_mode {node_boot_mode!r} on node {name!r}; expected {VALID_BOOT_MODES}"
            )
        node["boot_mode"] = node_boot_mode

        node["vcpu"] = int(node.get("vcpu", prof["vcpu"]))
        node["memory_mib"] = int(node.get("memory_mib", prof["memory_mib"]))
        node["disk_gib"] = int(node.get("disk_gib", prof["disk_gib"]))
        node["root_device"] = str(node.get("root_device", "/dev/vda"))

        resolved_nodes.append(node)

    if not resolved_nodes:
        raise ValueError("Config must define at least one node")

    return {
        "cluster": cluster,
        "network": network,
        "paths": paths,
        "sushy": sushy,
        "profile": chosen_profile,
        "nodes": resolved_nodes,
        "output_dir": str(output_dir.resolve()),
    }


def render_all(context: dict[str, Any], root: Path, output_dir: Path) -> list[Path]:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(root)),
        autoescape=False,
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
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(rendered, encoding="utf-8")
        if dest.suffix == ".xml":
            ET.fromstring(rendered)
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
        help="Override host directory for per-VM UEFI NVRAM files",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = repo_root()
    raw = load_config(args.config)
    ctx = validate_and_resolve(
        raw,
        profile=args.profile,
        boot_mode_override=args.boot_mode,
        network_mode_override=args.network_mode,
        sushy_bind_override=args.sushy_bind,
        disk_dir_override=args.disk_dir,
        nvram_dir_override=args.nvram_dir,
        output_dir=args.output_dir,
    )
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
