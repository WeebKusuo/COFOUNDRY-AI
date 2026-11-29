"""Client address behind reverse proxies (audit M19) and IPv6 rate-limit keys (audit M17)."""

from __future__ import annotations

from cofoundry_api.core.http import client_ip, ip_key


def scope(peer: str, *xff_lines: str) -> dict:
    return {"client": (peer, 50000),
            "headers": [(b"x-forwarded-for", line.encode("latin-1")) for line in xff_lines]}


def test_without_trusted_proxies_the_peer_is_used_and_forwarded_for_ignored():
    assert client_ip(scope("203.0.113.5", "1.2.3.4"), 0) == "203.0.113.5"


def test_one_trusted_hop_uses_the_address_the_proxy_appended():
    assert client_ip(scope("10.0.0.1", "198.51.100.7"), 1) == "198.51.100.7"
    # whatever the client wrote in front of it is ignored
    assert client_ip(scope("10.0.0.1", "1.2.3.4, 198.51.100.7"), 1) == "198.51.100.7"


def test_two_trusted_hops():
    # client -> CDN (appends client) -> load balancer 10.0.0.2 (appends CDN) -> API
    s = scope("10.0.0.2", "1.2.3.4, 198.51.100.7, 172.16.0.9")
    assert client_ip(s, 2) == "198.51.100.7"
    assert client_ip(s, 1) == "172.16.0.9"


def test_duplicated_header_lines_are_joined_in_order_so_a_spoofed_first_line_never_wins():
    # A proxy that ADDS its own X-Forwarded-For line (HAProxy `option forwardfor`) leaves the
    # client-controlled line first; before the fix the first line was used: "1.2.3.4".
    assert client_ip(scope("10.0.0.1", "1.2.3.4", "203.0.113.77"), 1) == "203.0.113.77"
    s = scope("10.0.0.2", "1.2.3.4, 9.9.9.9", "198.51.100.7", "172.16.0.9")
    assert client_ip(s, 2) == "198.51.100.7"


def test_more_trusted_hops_than_entries_uses_the_leftmost_entry():
    assert client_ip(scope("10.0.0.1", "198.51.100.7"), 3) == "198.51.100.7"


def test_a_non_address_in_the_trusted_position_falls_back_to_the_right_never_left():
    assert client_ip(scope("10.0.0.1", "1.2.3.4, garbage"), 1) == "10.0.0.1"
    assert client_ip(scope("10.0.0.2", "1.2.3.4, unknown, 198.51.100.7"), 2) == "198.51.100.7"


def test_ports_brackets_and_case_are_normalised():
    assert client_ip(scope("10.0.0.1", "[2001:DB8::1]:443"), 1) == "2001:db8::1"
    assert client_ip(scope("10.0.0.1", "198.51.100.7:5050"), 1) == "198.51.100.7"
    assert client_ip(scope("10.0.0.1", "2001:DB8:0:0::5"), 1) == "2001:db8::5"


def test_no_forwarded_for_header_uses_the_peer():
    assert client_ip(scope("10.0.0.1"), 1) == "10.0.0.1"
    assert client_ip({"headers": []}, 1) == "unknown"


def test_ipv6_keys_aggregate_a_whole_slash56():
    # 256 /64s of one subscriber's /56 share one budget ...
    assert ip_key("2001:db8:0:1::1") == ip_key("2001:db8:0:ff::1") == ip_key("2001:db8:0:a0:1:2:3:4")
    # ... different /56 prefixes do not
    assert ip_key("2001:db8:0:100::1") != ip_key("2001:db8::1")
    assert ip_key("2001:db8:100::1") != ip_key("2001:db8:200::1")
    assert ip_key("2001:db8::1").endswith("/56")


def test_ipv4_and_mapped_addresses_and_junk():
    assert ip_key("::ffff:203.0.113.7") == ip_key("203.0.113.7") == "ip:203.0.113.7"
    assert ip_key("203.0.113.7") != ip_key("203.0.113.8")
    assert ip_key("not-an-ip") == "ip:not-an-ip"
