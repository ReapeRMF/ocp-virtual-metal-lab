"""Validation tests for generated ocp-metal-ui and OpenShift inventory files."""

from __future__ import annotations

import ipaddress
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml


def _domain_facts(out_dir: Path) -> dict[str, dict[str, str]]:
    facts: dict[str, dict[str, str]] = {}
    for dom_xml in sorted((out_dir / "libvirt" / "domains").glob("*.xml")):
        root = ET.fromstring(dom_xml.read_text(encoding="utf-8"))
        name = root.findtext("name")
        assert name is not None
        mac_el = root.find("./devices/interface/mac")
        assert mac_el is not None
        facts[name] = {
            "uuid": root.findtext("uuid") or "",
            "mac": mac_el.attrib["address"],
        }
    return facts


@pytest.mark.parametrize("boot_mode,expected_ocp_mode", [("uefi", "UEFI"), ("bios", "legacy")])
def test_inventory_json_and_openshift_yamls_match_domains(
    run_render, boot_mode: str, expected_ocp_mode: str
) -> None:
    out_dir = run_render("--boot-mode", boot_mode, subdir=f"inv-{boot_mode}")
    dom_facts = _domain_facts(out_dir)

    # 1. ocp-metal-ui-inventory.json
    inv = json.loads(
        (out_dir / "inventory" / "ocp-metal-ui-inventory.json").read_text(encoding="utf-8")
    )
    assert inv["lab_inventory_version"] == "1.0"
    assert "schema_version" not in inv
    assert inv["network"]["libvirt_dhcp_enabled"] is False
    assert inv["cluster"]["machine_network"] == "192.0.2.0/24"
    assert len(inv["nodes"]) == 3

    net = ipaddress.ip_network("192.0.2.0/24")
    inv_by_name = {n["name"]: n for n in inv["nodes"]}
    assert set(inv_by_name.keys()) == set(dom_facts.keys())

    for name, node in inv_by_name.items():
        assert node["node_uuid"] == dom_facts[name]["uuid"]
        assert node["mac_address"] == dom_facts[name]["mac"]
        assert node["boot_mode"] == boot_mode
        assert ipaddress.ip_address(node["ip_address"]) in net
        assert node["bmc_address"].endswith(f"/redfish/v1/Systems/{node['node_uuid']}")
        assert node["redfish_system_url"].endswith(f"/redfish/v1/Systems/{node['node_uuid']}")

    # 2. agent-config.yaml
    agent_cfg = yaml.safe_load(
        (out_dir / "inventory" / "agent-config.yaml").read_text(encoding="utf-8")
    )
    assert agent_cfg["kind"] == "AgentConfig"
    assert agent_cfg["rendezvousIP"] == "192.0.2.21"
    assert len(agent_cfg["hosts"]) == 3
    for host in agent_cfg["hosts"]:
        short_name = host["hostname"].split(".")[0]
        assert host["interfaces"][0]["macAddress"] == dom_facts[short_name]["mac"]
        host_ip = host["networkConfig"]["interfaces"][0]["ipv4"]["address"][0]["ip"]
        assert host_ip == inv_by_name[short_name]["ip_address"]

    # 3. install-config.yaml
    install_cfg = yaml.safe_load(
        (out_dir / "inventory" / "install-config.yaml").read_text(encoding="utf-8")
    )
    assert install_cfg["baseDomain"] == "example.internal"
    assert install_cfg["controlPlane"]["replicas"] == 3
    bm_hosts = install_cfg["platform"]["baremetal"]["hosts"]
    assert len(bm_hosts) == 3
    for host in bm_hosts:
        name = host["name"]
        assert host["bootMACAddress"] == dom_facts[name]["mac"]
        assert host["bootMode"] == expected_ocp_mode
        assert host["bmc"]["address"].endswith(f"/redfish/v1/Systems/{dom_facts[name]['uuid']}")
        assert "CHANGE_ME" in host["bmc"]["username"]
        assert "CHANGE_ME" in host["bmc"]["password"]
