# Fix: Layout-Erkennung des Superuser-AIO blockiert nach dem Downgrade

**Repo:** `Camden-Winder/Qidi-Q2-superuser`, Datei `Q2/aio_menu.sh`, Funktion `detect_q2_firmware_layout()`.
**Symptom:** Nach einem Downgrade auf 1.1.1 (echtes `/home/mks`) verweigert der AIO den Dienst:

```
[ERR]  AIO RC3.04 is paused for the detected firmware layout.
[WARN] Detected layout: Q2 firmware 1.1.2 / qidi layout
[WARN] Detected /home/mks -> /home/qidi, qidi-client.service, or /home/qidi/QIDI_Client.
```

**Ursache:** Die drei Signale stehen mit `||` nebeneinander. Ein **Überrest** des alten Layouts (`/home/qidi/QIDI_Client`) genügt, um `q2_112` zu melden — auch wenn `/home/mks` längst ein echtes Verzeichnis ist und die Legacy-Units laufen. Beim Downgrade bleibt dieser Ordner zurück, weil `dpkg --remove qd-q2-system` nur paketeigene Dateien entfernt.

**Auswirkung:** Jeder Nutzer, der in-band herunterstuft, kann den AIO nicht starten, obwohl das Gerät korrekt im Legacy-Layout läuft. Der Workaround ist das Verschieben des Ordners — für ein Werkzeug, das „einfach funktionieren" soll, ist das keine Lösung.

## Änderung

Ein echtes `/home/mks` entscheidet vor allen Altlast-Markern. Die Reihenfolge der Prüfungen ist die ganze Korrektur:

```bash
detect_q2_firmware_layout() {
    local mks_target
    mks_target=$(readlink -f /home/mks 2>/dev/null || true)

    # Ein echtes /home/mks mit Konfiguration ist das staerkste Signal: nach einem
    # Downgrade bleiben Altlasten unter /home/qidi liegen und duerfen nicht gewinnen.
    if [ -z "$(readlink /home/mks 2>/dev/null)" ] && [ -d /home/mks/printer_data/config ]; then
        printf '%s\n' "legacy_mks"
        return 0
    fi

    if [ "$mks_target" = "/home/qidi" ] || \
       [ -d /home/qidi/QIDI_Client ] || \
       systemctl cat qidi-client.service >/dev/null 2>&1; then
        printf '%s\n' "q2_112"
        return 0
    fi

    if [ -d /home/mks/printer_data/config ]; then
        printf '%s\n' "legacy_mks"
        return 0
    fi

    printf '%s\n' "unknown"
}
```

Die letzte `if`-Prüfung bleibt als Auffangnetz, falls `/home/mks` ein Verzeichnis ohne Konfiguration ist.

## Prüfung (auf dem Drucker, nach dem Patch)

```bash
# 1. Syntax
bash -n Q2/aio_menu.sh

# 2. Erkennung direkt aufrufen
AIO_LAYOUT_OVERRIDE= bash -c 'source <(sed -n "/^detect_q2_firmware_layout()/,/^}/p" Q2/aio_menu.sh); detect_q2_firmware_layout'
# erwartet: legacy_mks

# 3. Gegenprobe mit Altlast
mkdir -p /home/qidi/QIDI_Client
# erwartet weiterhin: legacy_mks  (vor dem Patch: q2_112)
rmdir /home/qidi/QIDI_Client

# 4. Menüstart
bash Q2/aio_menu.sh     # Statuszeile zeigt Layout: legacy_mks, Menü 1 nicht mehr blockiert
```

## Testmatrix

| `/home/mks` | `/home/mks/printer_data/config` | `/home/qidi/QIDI_Client` | erwartet |
|---|---|---|---|
| Symlink → `/home/qidi` | — | ja | `q2_112` |
| echtes Verzeichnis | ja | **ja** | `legacy_mks` (vorher: `q2_112` — der Fehler) |
| echtes Verzeichnis | ja | nein | `legacy_mks` |
| echtes Verzeichnis | nein | nein | `unknown` |
| fehlt | nein | nein | `unknown` |

## Warum das in dieses Repo gehört

Der Downgrade ist die Voraussetzung für den AIO. Solange der AIO nach genau diesem Downgrade blockiert, ist die Kette für andere Nutzer nicht gangbar — die Korrektur ist drei Zeilen Umordnung und schließt eine Sackgasse, die jeder Betroffene sonst von Hand umgehen müsste.
