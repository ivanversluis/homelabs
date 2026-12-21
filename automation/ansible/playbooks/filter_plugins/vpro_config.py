"""Resolve non-secret AMT profiles without allowing arbitrary Ansible variables."""
import ipaddress
import json
from collections.abc import Mapping


NETWORK = ipaddress.IPv4Network("172.16.20.0/24")
DEFAULT_GATEWAY = "172.16.20.254"


class ProfileError(ValueError):
    """Only raise fixed, non-secret diagnostic messages."""


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProfileError("Duplicate key in VPRO_AMT_CONFIG_JSON")
        result[key] = value
    return result


def _mapping(value, allowed, message):
    if not isinstance(value, Mapping) or set(value) - set(allowed):
        raise ProfileError(message)
    return dict(value)


def _ipv4(value, message, local=False):
    if not isinstance(value, str):
        raise ProfileError(message)
    try:
        addr = ipaddress.IPv4Address(value)
    except ValueError:
        raise ProfileError(message) from None
    if addr.is_unspecified or addr.is_multicast or addr.is_loopback or addr == ipaddress.IPv4Address("255.255.255.255"):
        raise ProfileError(message)
    if local and (addr not in NETWORK or addr in (NETWORK.network_address, NETWORK.broadcast_address)):
        raise ProfileError(message)
    return str(addr)


def resolve_profiles(repo_config, raw_json, host_names, os_ips, selected_hosts,
                     legacy_ip="", legacy_gateway="", legacy_dns=""):
    """Return normalized profiles or a safe error, never echo input JSON.

    All addresses are validated across the fleet before a target may be changed.
    JSON replaces the repository map; old scalar variables remain compatible
    with single-node runs but may not be mixed with JSON.
    """
    try:
        known = set(host_names)
        os_addresses = {str(ip) for ip in os_ips}
        legacy = bool(legacy_ip or legacy_gateway or legacy_dns)
        if raw_json:
            if legacy:
                raise ProfileError("Remove legacy VPRO_AMT_IP/GATEWAY/DNS variables when using VPRO_AMT_CONFIG_JSON")
            try:
                config = json.loads(raw_json, object_pairs_hook=_unique_pairs)
            except (TypeError, json.JSONDecodeError):
                raise ProfileError("VPRO_AMT_CONFIG_JSON is not valid JSON") from None
            source = "Semaphore JSON environment"
        else:
            config = repo_config
            source = "Git inventory"

        config = _mapping(config, {"defaults", "nodes"}, "AMT profile must contain only defaults and nodes objects")
        defaults = _mapping(config.get("defaults", {}), {"gateway", "dns"}, "Only gateway and dns are allowed in AMT defaults")
        nodes = _mapping(config.get("nodes", {}), known, "AMT profile nodes must be known homelab inventory hostnames")
        nodes = {name: _mapping(value, {"amt_ip", "gateway", "dns"},
                                "AMT node profiles may contain only amt_ip, gateway and dns (no credentials)")
                 for name, value in nodes.items()}

        if legacy and not raw_json:
            if len(selected_hosts) == 1:
                target = selected_hosts[0]
                if target not in known:
                    raise ProfileError("Legacy AMT settings require a known target hostname")
                profile = dict(nodes.get(target, {}))
                for key, value in (("amt_ip", legacy_ip), ("gateway", legacy_gateway), ("dns", legacy_dns)):
                    if value:
                        profile[key] = value
                if profile:
                    nodes[target] = profile
                source = "Legacy single-node environment (Git defaults)"
            else:
                source = "Git inventory (legacy single-node settings ignored for fleet inventory)"

        default_gateway = _ipv4(defaults.get("gateway", DEFAULT_GATEWAY), "Invalid AMT default gateway", local=True)
        default_dns = _ipv4(defaults["dns"], "Invalid AMT default DNS IPv4") if "dns" in defaults else ""
        normalized = {}
        for name, profile in nodes.items():
            if "amt_ip" not in profile:
                raise ProfileError("Each AMT node profile requires amt_ip")
            address = _ipv4(profile["amt_ip"], "Invalid AMT node IPv4", local=True)
            gateway = _ipv4(profile.get("gateway", default_gateway), "Invalid AMT node gateway", local=True)
            dns = _ipv4(profile["dns"], "Invalid AMT node DNS IPv4") if "dns" in profile else default_dns
            if address in os_addresses or address == gateway or gateway in os_addresses:
                raise ProfileError("AMT address or gateway conflicts with a homelab OS address or gateway")
            normalized[name] = {"amt_ip": address, "gateway": gateway, "dns": dns}

        addresses = [profile["amt_ip"] for profile in normalized.values()]
        gateways = {default_gateway} | {profile["gateway"] for profile in normalized.values()}
        if len(addresses) != len(set(addresses)):
            raise ProfileError("Duplicate AMT IPv4 addresses in the fleet profile")
        if set(addresses) & gateways:
            raise ProfileError("An AMT IPv4 address conflicts with a configured gateway")
        return {"source": source, "nodes": normalized}
    except ProfileError as exc:
        return {"error": str(exc)}


class FilterModule:
    def filters(self):
        return {"vpro_resolve_profiles": resolve_profiles}
