"""Validation tests for libvirt network and bare-metal domain XML rendering."""

from __future__ import annotations

import copy
import ipaddress
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest


def test_network_xml_isolated_default(run_render) -> None:
    out_dir = run_render()
    net_xml = out_dir / "libvirt" / "network-ocp-pxe.xml"
    assert net_xml.is_file()

    root = ET.fromstring(net_xml.read_text(encoding="utf-8"))
    assert root.tag == "network"
    assert root.findtext("name") == "ocp-pxe"

    # Isolated mode: zero <forward> elements
    assert root.findall("forward") == []

    # Zero libvirt built-in DHCP so bastion dnsmasq / ocp-airgap owns PXE/DHCP/TFTP
    assert root.findall(".//dhcp") == []

    bridge = root.find("bridge")
    assert bridge is not None
    assert bridge.attrib["name"] == "virbr-ocp-pxe"

    ip_el = root.find("ip")
    assert ip_el is not None
    assert ip_el.attrib["address"] == "192.0.2.1"
    assert ip_el.attrib["netmask"] == "255.255.255.0"
    assert ipaddress.ip_address(ip_el.attrib["address"]) in ipaddress.ip_network("192.0.2.0/24")


def test_network_xml_nat_toggle(run_render) -> None:
    out_dir = run_render("--network-mode", "nat")
    net_xml = out_dir / "libvirt" / "network-ocp-pxe.xml"
    root = ET.fromstring(net_xml.read_text(encoding="utf-8"))
    fwd = root.find("forward")
    assert fwd is not None
    assert fwd.attrib.get("mode") == "nat"
    assert root.findall(".//dhcp") == []


@pytest.mark.parametrize("boot_mode", ["uefi", "bios"])
def test_domains_render_valid_xml_for_uefi_and_bios(run_render, boot_mode: str) -> None:
    out_dir = run_render("--boot-mode", boot_mode, subdir=f"out-{boot_mode}")
    expected_nodes = ["control-0", "control-1", "control-2"]

    seen_macs: set[str] = set()
    seen_uuids: set[str] = set()

    for node_name in expected_nodes:
        dom_xml = out_dir / "libvirt" / "domains" / f"{node_name}.xml"
        assert dom_xml.is_file()
        root = ET.fromstring(dom_xml.read_text(encoding="utf-8"))
        assert root.tag == "domain"
        assert root.findtext("name") == node_name

        node_uuid = root.findtext("uuid")
        assert node_uuid is not None
        uuid.UUID(node_uuid)
        assert node_uuid not in seen_uuids
        seen_uuids.add(node_uuid)

        # Boot order: network first, then hd
        os_el = root.find("os")
        assert os_el is not None
        boot_devs = [b.attrib["dev"] for b in os_el.findall("boot")]
        assert boot_devs == ["network", "hd"]

        loader = os_el.find("loader")
        nvram = os_el.find("nvram")
        if boot_mode == "uefi":
            assert loader is not None
            assert loader.attrib.get("type") == "pflash"
            assert nvram is not None
            # Default: no explicit path, so libvirt uses its own labelled NVRAM dir.
            assert nvram.attrib.get("template")
            assert not (nvram.text or "").strip()
        else:
            assert loader is None
            assert nvram is None

        # SMBIOS UUID matches domain UUID for hw_discovery / ocp-metal-ui identity
        smbios_entries = {
            e.attrib["name"]: e.text
            for e in root.findall("./sysinfo/system/entry")
        }
        assert smbios_entries["uuid"] == node_uuid
        assert smbios_entries["serial"].startswith("VM-CTRL-")

        # MAC uniqueness and locally-administered prefix
        mac_el = root.find("./devices/interface/mac")
        assert mac_el is not None
        mac = mac_el.attrib["address"]
        assert mac.startswith("52:54:00:aa:bb:")
        assert mac not in seen_macs
        seen_macs.add(mac)

        # Interface attaches to ocp-pxe network
        src_el = root.find("./devices/interface/source")
        assert src_el is not None
        assert src_el.attrib["network"] == "ocp-pxe"

    assert len(seen_macs) == 3
    assert len(seen_uuids) == 3


def test_profiles_lightweight_and_ocp_full(run_render) -> None:
    light_dir = run_render("--profile", "lightweight", subdir="light")
    full_dir = run_render("--profile", "ocp-full", subdir="full")

    light_root = ET.fromstring(
        (light_dir / "libvirt" / "domains" / "control-0.xml").read_text(encoding="utf-8")
    )
    full_root = ET.fromstring(
        (full_dir / "libvirt" / "domains" / "control-0.xml").read_text(encoding="utf-8")
    )

    assert light_root.findtext("vcpu") == "2"
    assert light_root.findtext("memory") == "4096"
    assert full_root.findtext("vcpu") == "4"
    assert full_root.findtext("memory") == "16384"


def test_validation_rejects_duplicate_mac_and_out_of_subnet_ip(
    repo_root: Path, render_lab_module, tmp_path: Path
) -> None:
    base_cfg = render_lab_module.load_config(repo_root / "config" / "nodes.yml")

    dup_mac = copy.deepcopy(base_cfg)
    dup_mac["nodes"][1]["mac"] = dup_mac["nodes"][0]["mac"]
    with pytest.raises(ValueError, match="Duplicate MAC"):
        render_lab_module.validate_and_resolve(dup_mac, output_dir=tmp_path)

    bad_ip = copy.deepcopy(base_cfg)
    bad_ip["nodes"][0]["ip"] = "198.51.100.10"
    with pytest.raises(ValueError, match="outside"):
        render_lab_module.validate_and_resolve(bad_ip, output_dir=tmp_path)
