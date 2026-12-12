"""Pure-Python mDNS discovery and SNMP v1 client for the Canon PRO-300."""

from __future__ import annotations

import re
import socket
import struct
import time

from .config import ABSORBER_SNMP_INDEX, CHANNELS

MDNS_ADDR = ("224.0.0.251", 5353)
SNMP_PORT = 161

OID_SYS_DESCR = "1.3.6.1.2.1.1.1.0"
OID_PAGE_COUNT = "1.3.6.1.2.1.43.10.2.1.4.1.1"
OID_SUPPLY_LEVEL_PREFIX = "1.3.6.1.2.1.43.11.1.1.9.1"

CANON_COUNTER_OIDS: dict[str, str] = {
    "large_pages": "1.3.6.1.4.1.1602.1.11.2.1.1.3.3",
    "small_pages": "1.3.6.1.4.1.1602.1.11.2.1.1.3.4",
    "bw_large_pages": "1.3.6.1.4.1.1602.1.11.2.1.1.3.8",
    "bw_small_pages": "1.3.6.1.4.1.1602.1.11.2.1.1.3.9",
    "color_large_pages": "1.3.6.1.4.1.1602.1.11.2.1.1.3.12",
    "color_small_pages": "1.3.6.1.4.1.1602.1.11.2.1.1.3.13",
}

_PRO300_RE = re.compile(r"(pro-?300|canon)", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Minimal DNS / mDNS encoder & decoder (RFC 1035 / RFC 6762)
# ---------------------------------------------------------------------------


def _encode_dns_name(name: str) -> bytes:
    parts = [part.encode("utf-8") for part in name.strip(".").split(".") if part]
    return b"".join(bytes([len(p)]) + p for p in parts) + b"\x00"


def _build_mdns_ptr_query(service: str, unicast_response: bool = True) -> bytes:
    header = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
    qclass = 0x8001 if unicast_response else 0x0001
    question = _encode_dns_name(service) + struct.pack("!HH", 12, qclass)
    return header + question


def _read_dns_name(data: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    next_offset = offset
    seen_offsets: set[int] = set()

    while offset < len(data):
        if offset in seen_offsets:
            break
        seen_offsets.add(offset)
        length = data[offset]
        if length == 0:
            if not jumped:
                next_offset = offset + 1
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(data):
                break
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if not jumped:
                next_offset = offset + 2
                jumped = True
            offset = pointer
            continue
        offset += 1
        end = offset + length
        if end > len(data):
            break
        labels.append(data[offset:end].decode("utf-8", errors="replace"))
        offset = end
        if not jumped:
            next_offset = offset

    return ".".join(labels), next_offset


def _parse_txt_records(rdata: bytes) -> dict[str, str]:
    entries: dict[str, str] = {}
    pos = 0
    while pos < len(rdata):
        length = rdata[pos]
        pos += 1
        if pos + length > len(rdata):
            break
        item = rdata[pos : pos + length].decode("utf-8", errors="replace")
        pos += length
        if "=" in item:
            k, v = item.split("=", 1)
            entries[k.lower()] = v
        elif item:
            entries[item.lower()] = ""
    return entries


def _parse_mdns_response(packet: bytes, sender_ip: str) -> dict[str, str] | None:
    if len(packet) < 12:
        return None
    _, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", packet[:12])
    if (flags & 0x8000) == 0:
        return None  # Not a DNS response

    offset = 12
    for _ in range(qdcount):
        _, offset = _read_dns_name(packet, offset)
        offset += 4
        if offset > len(packet):
            return None

    ips: list[str] = []
    candidates: list[str] = []
    txt_fields: dict[str, str] = {}

    total_rrs = ancount + nscount + arcount
    for _ in range(total_rrs):
        if offset >= len(packet):
            break
        rr_name, offset = _read_dns_name(packet, offset)
        if offset + 10 > len(packet):
            break
        rtype, _, _, rdlength = struct.unpack("!HHIH", packet[offset : offset + 10])
        offset += 10
        if offset + rdlength > len(packet):
            break
        rdata_start = offset
        rdata = packet[offset : offset + rdlength]
        offset += rdlength

        if rr_name:
            candidates.append(rr_name)

        if rtype == 1 and rdlength == 4:  # A record
            ips.append(socket.inet_ntoa(rdata))
        elif rtype == 12:  # PTR
            target, _ = _read_dns_name(packet, rdata_start)
            if target:
                candidates.append(target)
        elif rtype == 33 and rdlength > 6:  # SRV
            target, _ = _read_dns_name(packet, rdata_start + 6)
            if target:
                candidates.append(target)
        elif rtype == 16:  # TXT
            parsed = _parse_txt_records(rdata)
            txt_fields.update(parsed)
            candidates.extend(parsed.values())

    searchable = " ".join(candidates)
    if not _PRO300_RE.search(searchable):
        return None

    # Prefer explicit product/model fields from TXT, then clean PTR service label
    model = (
        txt_fields.get("ty")
        or txt_fields.get("usb_mdl")
        or txt_fields.get("product", "").strip("()")
    )
    if not model:
        for item in candidates:
            if _PRO300_RE.search(item):
                model = item.split("._ipp.", 1)[0].split(".local", 1)[0]
                break

    return {
        "ip": ips[0] if ips else sender_ip,
        "model": model or "Canon PRO-300",
    }


def discover_pro300(timeout: float = 2.0) -> dict[str, str] | None:
    """Discover a Canon PRO-300 printer on the local network via mDNS (_ipp._tcp.local)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.bind(("", 0))
        sock.settimeout(min(0.4, max(0.1, timeout / 4)))

        sock.sendto(_build_mdns_ptr_query("_ipp._tcp.local", unicast_response=True), MDNS_ADDR)
        sock.sendto(_build_mdns_ptr_query("_ipp._tcp.local", unicast_response=False), MDNS_ADDR)

        deadline = time.monotonic() + timeout
        fallback_canon: dict[str, str] | None = None

        while time.monotonic() < deadline:
            try:
                data, (sender_ip, _) = sock.recvfrom(8192)
            except TimeoutError:
                continue
            except OSError:
                break

            match = _parse_mdns_response(data, sender_ip)
            if not match:
                continue
            if re.search(r"pro-?300", match["model"], re.IGNORECASE) or b"pro-300" in data.lower() or b"pro300" in data.lower():
                return match
            if fallback_canon is None:
                fallback_canon = match

        return fallback_canon
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# Pure-Python ASN.1 BER & SNMP v1 encoder/decoder
# ---------------------------------------------------------------------------


def _encode_ber_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    length_bytes = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(length_bytes)]) + length_bytes


def _encode_tlv(tag: int, payload: bytes) -> bytes:
    return bytes([tag]) + _encode_ber_length(len(payload)) + payload


def _encode_int(value: int) -> bytes:
    if value == 0:
        return _encode_tlv(0x02, b"\x00")
    byte_len = (value.bit_length() + 8) // 8
    return _encode_tlv(0x02, value.to_bytes(byte_len, "big", signed=True))


def _encode_oid(oid: str) -> bytes:
    parts = [int(p) for p in oid.strip(".").split(".")]
    if len(parts) < 2:
        raise ValueError(f"Invalid OID: {oid}")
    out = bytearray([40 * parts[0] + parts[1]])
    for subid in parts[2:]:
        if subid == 0:
            out.append(0)
            continue
        chunks: list[int] = []
        val = subid
        while val > 0:
            chunks.append(val & 0x7F)
            val >>= 7
        for i in range(len(chunks) - 1, -1, -1):
            b = chunks[i] | (0x80 if i > 0 else 0)
            out.append(b)
    return _encode_tlv(0x06, bytes(out))


def _decode_ber_length(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise ValueError("Truncated BER length")
    first = data[offset]
    offset += 1
    if first < 0x80:
        return first, offset
    num_bytes = first & 0x7F
    if num_bytes == 0 or offset + num_bytes > len(data):
        raise ValueError("Invalid BER length")
    length = int.from_bytes(data[offset : offset + num_bytes], "big")
    return length, offset + num_bytes


def _decode_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset >= len(data):
        raise ValueError("Truncated BER TLV")
    tag = data[offset]
    length, val_start = _decode_ber_length(data, offset + 1)
    val_end = val_start + length
    if val_end > len(data):
        raise ValueError("Truncated BER value")
    return tag, data[val_start:val_end], val_end


def _decode_oid(payload: bytes) -> str:
    if not payload:
        return ""
    first = payload[0]
    parts = [first // 40, first % 40]
    val = 0
    for b in payload[1:]:
        val = (val << 7) | (b & 0x7F)
        if (b & 0x80) == 0:
            parts.append(val)
            val = 0
    return ".".join(str(p) for p in parts)


def _decode_value(tag: int, payload: bytes) -> int | str | None:
    if tag == 0x02:  # INTEGER (signed)
        return int.from_bytes(payload, "big", signed=True) if payload else 0
    if tag in (0x41, 0x42, 0x43):  # Counter32, Gauge32, TimeTicks (unsigned)
        return int.from_bytes(payload, "big", signed=False) if payload else 0
    if tag == 0x04:  # OCTET STRING
        return payload.decode("utf-8", errors="replace").strip("\x00 \r\n\t")
    if tag == 0x06:  # OBJECT IDENTIFIER
        return _decode_oid(payload)
    if tag in (0x05, 0x80, 0x81, 0x82):  # NULL or noSuch*
        return None
    return payload.hex()


def _build_snmp_v1_get(oids: list[str], request_id: int, community: str = "public") -> bytes:
    varbinds = b"".join(
        _encode_tlv(0x30, _encode_oid(oid) + b"\x05\x00") for oid in oids
    )
    varbind_list = _encode_tlv(0x30, varbinds)
    pdu_body = (
        _encode_int(request_id)
        + _encode_int(0)  # error-status
        + _encode_int(0)  # error-index
        + varbind_list
    )
    pdu = _encode_tlv(0xA0, pdu_body)  # GetRequest-PDU
    msg_body = (
        _encode_int(0)  # SNMP v1
        + _encode_tlv(0x04, community.encode("ascii"))
        + pdu
    )
    return _encode_tlv(0x30, msg_body)


def _parse_snmp_response(packet: bytes, expected_req_id: int) -> tuple[int, int, dict[str, int | str | None]]:
    tag, msg_body, _ = _decode_tlv(packet, 0)
    if tag != 0x30:
        raise ValueError("SNMP response is not a SEQUENCE")

    pos = 0
    ver_tag, ver_val, pos = _decode_tlv(msg_body, pos)
    if ver_tag != 0x02 or int.from_bytes(ver_val, "big", signed=True) != 0:
        raise ValueError("Unexpected SNMP version in response")

    _, _, pos = _decode_tlv(msg_body, pos)  # community
    pdu_tag, pdu_body, _ = _decode_tlv(msg_body, pos)
    if pdu_tag != 0xA2:  # GetResponse-PDU
        raise ValueError(f"Unexpected SNMP PDU tag: 0x{pdu_tag:02x}")

    ppos = 0
    _, req_val, ppos = _decode_tlv(pdu_body, ppos)
    req_id = int.from_bytes(req_val, "big", signed=True)
    if req_id != expected_req_id:
        raise ValueError("SNMP response request-id mismatch")

    _, err_stat_val, ppos = _decode_tlv(pdu_body, ppos)
    _, err_idx_val, ppos = _decode_tlv(pdu_body, ppos)
    error_status = int.from_bytes(err_stat_val, "big", signed=True)
    error_index = int.from_bytes(err_idx_val, "big", signed=True)

    vbl_tag, vbl_body, _ = _decode_tlv(pdu_body, ppos)
    if vbl_tag != 0x30:
        raise ValueError("Invalid SNMP VarBindList")

    results: dict[str, int | str | None] = {}
    vpos = 0
    while vpos < len(vbl_body):
        vb_tag, vb_body, vpos = _decode_tlv(vbl_body, vpos)
        if vb_tag != 0x30:
            raise ValueError("Invalid SNMP VarBind")
        oid_tag, oid_val, inner_pos = _decode_tlv(vb_body, 0)
        if oid_tag != 0x06:
            raise ValueError("Expected OID in VarBind")
        val_tag, val_bytes, _ = _decode_tlv(vb_body, inner_pos)
        results[_decode_oid(oid_val)] = _decode_value(val_tag, val_bytes)

    return error_status, error_index, results


def _snmp_get_raw(
    sock: socket.socket,
    ip: str,
    oids: list[str],
    request_id: int,
) -> tuple[int, int, dict[str, int | str | None]]:
    packet = _build_snmp_v1_get(oids, request_id)
    sock.sendto(packet, (ip, SNMP_PORT))
    while True:
        data, _ = sock.recvfrom(8192)
        try:
            return _parse_snmp_response(data, request_id)
        except ValueError:
            # Ignore stray/mismatched packets until socket timeout
            continue


def poll_pro300(ip: str, timeout: float = 2.0) -> dict[str, object]:
    """Poll Canon PRO-300 status, page count, absorber, and 10 ink channels via SNMP v1."""
    clean_ip = (ip or "").strip()
    if not clean_ip:
        raise RuntimeError("Printer IP address is empty.")

    channel_oids = {
        f"{OID_SUPPLY_LEVEL_PREFIX}.{ch['index']}": str(ch["channel"])
        for ch in CHANNELS
    }
    absorber_oid = f"{OID_SUPPLY_LEVEL_PREFIX}.{ABSORBER_SNMP_INDEX}"
    all_oids = [OID_SYS_DESCR, OID_PAGE_COUNT, *channel_oids.keys(), absorber_oid]

    req_id = int(time.monotonic() * 1000) & 0x7FFFFFFF or 1
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        try:
            err_status, err_index, values = _snmp_get_raw(sock, clean_ip, all_oids, req_id)
        except TimeoutError as exc:
            raise RuntimeError(
                f"Printer at {clean_ip} timed out (SNMP port 161). Check power and network connection."
            ) from exc
        except socket.gaierror as exc:
            raise RuntimeError(f"Invalid printer host or IP '{clean_ip}': {exc}") from exc
        except OSError as exc:
            raise RuntimeError(f"Cannot reach printer at {clean_ip}: {exc}") from exc

        # If a multi-varbind request failed (e.g. an optional OID missing), retry per OID
        if err_status != 0:
            values = {}
            for offset_idx, oid in enumerate(all_oids, start=1):
                try:
                    s_err, _, single = _snmp_get_raw(sock, clean_ip, [oid], req_id + offset_idx)
                    if s_err == 0:
                        values.update(single)
                except TimeoutError as exc:
                    raise RuntimeError(
                        f"Printer at {clean_ip} stopped responding during SNMP poll."
                    ) from exc
                except OSError as exc:
                    raise RuntimeError(f"SNMP error polling {clean_ip}: {exc}") from exc
            if not values:
                raise RuntimeError(
                    f"Printer at {clean_ip} rejected SNMP query (error {err_status} at index {err_index})."
                )

        # Optional Canon private page counters (never fail poll if unsupported)
        counter_values: dict[str, int | str | None] = {}
        counter_oids = list(CANON_COUNTER_OIDS.values())
        try:
            c_err, _, c_res = _snmp_get_raw(sock, clean_ip, counter_oids, req_id + 100)
            if c_err == 0:
                counter_values = c_res
            else:
                for idx, coid in enumerate(counter_oids, start=1):
                    try:
                        sc_err, _, single = _snmp_get_raw(sock, clean_ip, [coid], req_id + 100 + idx)
                        if sc_err == 0:
                            counter_values.update(single)
                    except (TimeoutError, OSError):
                        continue
        except (TimeoutError, OSError):
            pass
    finally:
        sock.close()

    raw_descr = values.get(OID_SYS_DESCR)
    raw_pages = values.get(OID_PAGE_COUNT)
    if raw_pages is None or not isinstance(raw_pages, int):
        raise RuntimeError(
            f"Printer at {clean_ip} did not return a valid PRO-300 page counter."
        )

    levels: dict[str, int] = {}
    for oid, channel_code in channel_oids.items():
        val = values.get(oid)
        if not isinstance(val, int) or val < 0:
            raise RuntimeError(
                f"Printer at {clean_ip} returned invalid ink level for {channel_code}: {val!r}"
            )
        levels[channel_code] = min(100, val)

    raw_absorber = values.get(absorber_oid)
    absorber_level = (
        min(100, raw_absorber)
        if isinstance(raw_absorber, int) and raw_absorber >= 0
        else None
    )

    counters: dict[str, int] = {}
    for key, oid in CANON_COUNTER_OIDS.items():
        cval = counter_values.get(oid)
        if isinstance(cval, int) and cval >= 0:
            counters[key] = cval

    model = str(raw_descr) if raw_descr else "Canon PRO-300 series"
    return {
        "ip": clean_ip,
        "model": model,
        "page_count": raw_pages,
        "absorber_level": absorber_level,
        "levels": levels,
        "counters": counters,
    }
