#!/usr/bin/env python3
"""BrickMesh — węzły i radar (krok 5 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- _refresh_nodes_async() (budowa wierszy z kontaktów MeshCore) ->
  build_meshcore_node_rows() (wiersze + contact_types + contact_paths)
- _load_meshtastic_nodes() -> build_meshtastic_node_rows()
  (wiersze z nodeDB Meshtastic, sortowanie wg lastHeard malejąco)
- _nodes_items() -> nodes_items() (pełna lista wierszy zakładki
  Nodes: public + węzły + stopka)
- run_traceroute() (zagnieżdżona _fmt_path) -> format_path() oraz
  traceroute_popup_lines() (trzy linie popupu + ścieżka OUT)
- run_range_ping() -> format_stats_line() (linia "Stats: RX=.. TX=..")
  i trim_rssi_history() (przycinanie historii do 10 wpisów)

W brickmesh.py zostają cienkie delegaty (stan aplikacji, async,
radio, logowanie, UI) — dokładnie jak w kroku 4 dla czatu.

Pominięte jako niewydzielalne bez zmiany zachowania:
- refresh_nodes() — orkiestracja: gałęzie protokołu (Meshtastic /
  MeshCore), prechecki połączenia, wywołanie async przez
  run_coroutine_threadsafe z timeoutem; w brickmesh.py zostaje cała.
- _refresh_nodes_async() — poza budową wierszy to czysty async
  (get_contacts, pobranie pending_contacts z biblioteki) i stan
  aplikacji (nodes_list, node_targets, log); w brickmesh.py
  zostaje cała metoda, z nowego modułu korzysta tylko z budowy
  wierszy.
- run_traceroute() — wywołanie radia (send_path_discovery_sync),
  obsługa braku odpowiedzi, zapis trace_popup / rssi_history
  i log; w brickmesh.py zostaje cała metoda, z nowego modułu
  korzysta tylko z formatowania ścieżek i linii popupu.
- run_range_ping() — wysyłka advertu (send_advert), pobranie
  statystyk (get_stats_packets) i znaczniki czasu; w brickmesh.py
  zostaje cała metoda, z nowego modułu korzysta tylko z linii
  statystyk i przycinania historii.
- _nodes_items() w draw() / handle_action() — indeksy i wybór
  wierszy to UI; delegat w brickmesh.py zwraca tylko listę
  z nowego modułu.
- draw() / handle_action() / handle_nav() i reszta UI — widok
  zakładki Nodes i radaru zostaje w brickmesh.py bez zmian.

Tylko stdlib — ten moduł nie importuje nic poza niczym (czyste
funkcje na danych wejściowych; formatowanie czasu i nazw węzłów
dostaje jako parametry, żeby nie zależeć od brickmesh_utils).
Żadnych nowych importów top-level, których mogłoby nie być
w Pythonie 3.12.8 na cegle (Knulli). Lekcja z kroku 2: ryzykowne
importy tylko leniwe, wewnątrz funkcji — tu nie ma żadnych.
"""


def build_meshcore_node_rows(contacts, format_node_name, format_last_seen):
    """Build sorted node rows from a MeshCore contacts dict.

    contacts — dict klucz publiczny -> dict kontaktu (adv_name,
    type, last_advert / lastmod, out_path_len),
    format_node_name / format_last_seen — funkcje formatujące
    (w aplikacji: self._format_node_name / self._format_last_seen
    z brickmesh_utils.py).

    Zwraca (rows, contact_types, contact_paths):
    - rows: lista krotek (grupa, -ts, entry, dname, klucz), gdzie
      grupa to 0 = pokój (#), 1 = repeater (-), 2 = użytkownik;
      posortowane wg (grupa, -ts, entry.lower()),
    - contact_types: klucz publiczny (małe litery) -> typ (int),
    - contact_paths: klucz publiczny (małe litery) -> out_path_len.
    """
    rows = []
    for k, v in contacts.items():
        if isinstance(v, dict):
            nm = v.get("adv_name", k[:8])
            ctype_i = int(v.get("type", 1) or 1)
            dname = format_node_name(nm, ctype_i)
            ts = v.get("last_advert") or v.get("lastmod") or 0
            seen = format_last_seen(ts)
            plen = v.get("out_path_len", -1)
            hop_s = f" {plen}h" if isinstance(plen, int) and 0 <= plen < 64 else ""
            entry = f"{dname} ({k[:6]}){hop_s} - {seen}"
            rows.append((0 if ctype_i == 3 else (1 if ctype_i == 2 else 2), -ts, entry, dname, k))
    rows.sort(key=lambda r: (r[0], r[1], r[2].lower()))
    # Typ i trasa per klucz publiczny (pkt 13, 18): potrzebne
    # do ostrzeżeń przed DM-em i do wyboru timeoutu ACK.
    contact_types = {}
    contact_paths = {}
    for k, v in contacts.items():
        if isinstance(v, dict):
            try:
                contact_types[str(k).lower()] = int(v.get("type", 1) or 1)
            except Exception:
                contact_types[str(k).lower()] = 1
            try:
                contact_paths[str(k).lower()] = int(v.get("out_path_len", -1))
            except Exception:
                contact_paths[str(k).lower()] = -1
    return rows, contact_types, contact_paths


def build_meshtastic_node_rows(nodes, format_last_seen):
    """Build sorted node rows from a Meshtastic nodeDB dict.

    nodes — dict id węzła -> dict węzła (user.longName,
    user.shortName, lastHeard), format_last_seen — funkcja
    formatująca (w aplikacji: self._format_last_seen).

    Zwraca listę krotek (ts, entry, nazwa, id), posortowaną
    wg lastHeard malejąco.
    """
    rows = []
    for nid, n in nodes.items():
        nm = n.get("user", {}).get("longName", str(nid))
        short = n.get("user", {}).get("shortName", "?")
        ts = n.get("lastHeard") or 0
        seen = format_last_seen(ts)
        entry = f"{nm} ({short}) - {seen}"
        rows.append((ts, entry, nm, nid))
    rows.sort(key=lambda r: r[0], reverse=True)
    return rows


def nodes_items(nodes_list, pending_count):
    """Full row list of the Nodes tab (public + nodes + footer).

    nodes_list — lista wpisów węzłów (self.nodes_list),
    pending_count — liczba oczekujących kontaktów
    (len(self.pending_contacts)).
    """
    return (
        ["Channel 0: Public"]
        + list(nodes_list)
        + [
            "Refresh Nodes",
            "Import Contacts (contacts_import.txt)",
            "Add Contact (OSK)",
            "Export My Contact (my_contact.txt)",
            "Show My QR Code",
            "Traceroute",
            f"Pending Contacts ({pending_count})",
        ]
    )


def format_path(hex_p, hlen, node_targets):
    """Format a traceroute path hash into a readable hop chain.

    hex_p — ścieżka jako hex ("" = bezpośrednio),
    hlen — długość hasha jednego hopu w bajtach,
    node_targets — dict wpis -> (nazwa, klucz publiczny);
    hop jest rozpoznawany po prefiksie klucza (case-insensitive)
    i pokazywany jako "Nazwa(hex)"; nierozpoznany hop zostaje
    samym hexem.
    """
    if not hex_p:
        return "Direct (0 hops)"
    step = max(2, int(hlen or 1) * 2)
    hops = [hex_p[i : i + step] for i in range(0, len(hex_p), step)]
    names = []
    for h in hops:
        found = h
        for _e, (nm, tid) in node_targets.items():
            if isinstance(tid, str) and tid.lower().startswith(h.lower()):
                found = f"{nm}({h})"
                break
        names.append(found)
    return " -> ".join(names)


def traceroute_popup_lines(target_name, payload, node_targets):
    """Build traceroute popup lines from a path discovery payload.

    payload — dict odpowiedzi (out_path, out_path_hash_len,
    out_path_len, in_path, in_path_hash_len, in_path_len),
    node_targets — jak w format_path().

    Zwraca (lines, out_s): lines to trzy linie popupu
    (tytuł, OUT, IN), out_s to sformatowana ścieżka OUT
    (trafia też do rssi_history i logu w delegacie).
    """
    out_s = format_path(payload.get("out_path", ""), payload.get("out_path_hash_len", 1), node_targets)
    in_s = format_path(payload.get("in_path", ""), payload.get("in_path_hash_len", 1), node_targets)
    lines = [
        f"Traceroute: {target_name}",
        f"OUT ({payload.get('out_path_len', 0)}h): {out_s}",
        f"IN  ({payload.get('in_path_len', 0)}h): {in_s}",
    ]
    return lines, out_s


def format_stats_line(payload):
    """Format a get_stats_packets payload as an RSSI history line.

    Zwraca "Stats: RX=<recv> TX=<sent>" albo None, gdy payload
    nie jest niepustym dict-em (wtedy delegat nic nie dopisuje).
    """
    if isinstance(payload, dict) and payload:
        return f"Stats: RX={payload.get('recv', '?')} TX={payload.get('sent', '?')}"
    return None


def trim_rssi_history(history, limit=10):
    """Trim RSSI history to the last `limit` entries."""
    if len(history) > limit:
        return history[-limit:]
    return history
