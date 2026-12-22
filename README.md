# Twitch Presence

Zeigt auf deinem Discord-Profil automatisch **Watching Twitch** mit dem Streamer, den du gerade im Browser schaust (Name, Profilbild, Laufzeit, Button zum Kanal).

Shows **Watching Twitch** on your Discord profile with the channel you are currently watching in your browser (name, avatar, elapsed time, button to the channel).

## Benutzen / Use

1. Unter *Releases* die `TwitchPresence.zip` herunterladen und entpacken.
2. `TwitchPresence.exe` doppelklicken. Kein Fenster, es laeuft im Hintergrund (Beenden im Task-Manager).
3. Discord-Desktop-App offen lassen und einen Twitch-Kanal im Browser oeffnen. Nach hoechstens 15 Sekunden erscheint die Anzeige.

Windows only. Discord desktop app required (the browser version has no Rich Presence).
Die `.exe` ist nicht signiert, SmartScreen/Defender kann warnen.

## Funktionsweise / How it works

- Liest die Fenstertitel der Browser (`<Kanal> - Twitch`). Nur der aktive Tab eines Browserfensters zaehlt.
- Setzt die Presence ueber die lokale Discord-IPC-Pipe (`discord-ipc-N`). Sie laeuft nur auf deinem PC, solange das Programm laeuft.
- Das Profilbild wird von der Twitch-Kanalseite (`og:image`) gelesen und nur zwischengespeichert.
- Logdatei: `%TEMP%\TwitchPresence.log`

## Einstellungen / Config (`config.json`)

| Schluessel | Bedeutung |
| --- | --- |
| `client_id` | Application ID der Discord-App. Der Name der App steht als "Watching <Name>". |
| `details_template` | Obere Zeile, `{channel}` wird ersetzt |
| `state` | Untere Zeile |
| `show_timer`, `show_avatar` | Laufzeit / Profilbild an oder aus |
| `poll_seconds` | Pruefintervall |
| `button_label` | Button-Text, leer = kein Button |
| `ignore_titles` | Seitentitel, die kein Kanal sind ("Browse", "Following", ...) |

Eigene Discord-App: im Developer Portal anlegen, Name setzen ("Twitch"), Application ID in `config.json` eintragen.

## Aus dem Quellcode / From source

Python 3.8+, keine Abhaengigkeiten:

```
python presence.py
```

Exe bauen:

```
pip install pyinstaller
pyinstaller --onefile --noconsole --name TwitchPresence --add-data "config.json;." presence.py
```
