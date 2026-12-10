## Unreleased – Neustartfeste Zuständigkeit / Ownership across restarts

- Optional maximum off duration per shed load: forced restore regardless of budget, live control and simulation, after the minimum off duration, staggered by 10 s, retried every 60 s until confirmed, notification after two failed attempts.
- Optional minimum on duration before a switch may be shed (required with a maximum off duration).
- Optional ownership of shed loads across restarts and reloads (requires a maximum off duration): persisted switch-off times and heartbeat; short interruption → continue managing, longer/unknown interruption or maximum off duration reached → switch on; already on → release. Stored data is deleted when the option is off.
- Optionale maximale Ausschaltdauer, Mindest-Einschaltdauer und neustartfeste Verwaltung abgeworfener Lasten. Standardverhalten unverändert (alle Optionen aus).

## 0.4.1 (2026-12-05) – Home Connect

- Home Connect pause/resume, PV-optimized dishwasher start and program timing are regular optional features. Activation requirements, device compatibility checks and safety limitations remain unchanged.
- Home-Connect-Pause/Fortsetzung, PV-optimierter Geschirrspülerstart und Programmzeiten sind reguläre optionale Funktionen. Freigaben, Gerätekompatibilität und Sicherheitsgrenzen bleiben unverändert.
- Authorized dishwasher cycles remain eligible after the PV deadline and across midnight in the same HA runtime; no forced next-day preview.
- Optional same-device standby wake-up with confirmation and renewed safety checks; manual starts consume authorization.
- Freigegebene Spülgänge bleiben nach der PV-Frist und über Mitternacht startberechtigt. Standby-Einschaltung mit erneuter Sicherheitsprüfung, manuelle Starts verbrauchen die Freigabe.

## 0.4.0 (2026-12-02) – Verbrauchsmessende Schalter / Metered load selection

- Optional, manufacturer-independent dynamic shedding of explicitly approved switches with active-power sensors (e.g. Shelly, Tasmota).
- Explicit sensor-to-switch mapping, with suggestions only for unambiguous same-device matches.
- Configurable standby threshold (default 10 W) and W/kW normalization. Fresh, valid readings at or below the threshold skip that switch; missing, invalid or stale readings retain static selection.
- Existing shedding priorities, conservative restoration estimates, and restart safety policies remain unchanged.
- The new feature is opt-in and experimental pending documented physical validation. Use simulation first and only approved non-critical loads.
- German/English configuration and documentation. Direct go-e and Victron integrations are not included.
- Regular release; the publication workflow requires Python, Hassfest, HACS and isolated Home Assistant runtime checks.

## 0.3.6 (2026-11-19)

- Experimental optional Home Connect PauseProgram/ResumeProgram support through existing Home Assistant entities.
- Confirmed pause ownership and cautious restoration using conservative power, stable reserve and minimum downtime.
- Preserve existing evcc controller and existing switch-load behavior from 0.3.5.
- No guaranteed peak limiting via Home Connect cloud; no automatic recovery after restart.

# Versionshistorie

## 0.3.5 – Erstes reguläres Release (2026-11-13)

- Erste reguläre, nicht als Prerelease gekennzeichnete Veröffentlichung von V15 Lastmanagement. Version 0.3.5 basiert funktional auf Beta 5 (`0.3.5b5`).
- **Regulärer Funktionsumfang:** Überwachung fester 15-Minuten-Zeitfenster, Netzbezug und Leistungsprognose, konservatives Restbudget, priorisierte Abschaltung konfigurierter unkritischer Verbraucher, optionale sichere Wiedereinschaltung selbst abgeschalteter Verbraucher, Diagnose und Probelauf.
- **Experimentell, weiterhin nur als Pilot:** optionale evcc-Ladestromsteuerung samt Ladepause und Wiederaufnahme. Separat einzurichten und ausdrücklich zu aktivieren. Bislang mit virtuellen Home-Assistant-/evcc-Entitäten, **nicht mit realer evcc-/Wallbox-/Fahrzeughardware** getestet. Keine Freigabe für ungeprüften produktiven Betrieb.
- Für die bisherige Beta 5: 63 Logiktests und 14 Home-Assistant-Integrationstests sowie acht virtuelle Docker-Praxisszenarien erfolgreich. Die Release-Prüfungen werden für 0.3.5 erneut ausgeführt.
- Installations- und Updatehinweise für den **Home Assistant Marketplace** aktualisiert. Für 0.3.5 ist keine Aktivierung der Pre-release-Option notwendig.
- Bestehende Konfigurationen und Entitätskennungen bleiben erhalten. Keine automatischen Last- oder evcc-Steuerfreigaben nach Neustart/Reload.
- **Sicherheitsgrenze:** V15 ist keine geeichte oder garantierte Viertelstunden-Spitzenleistungsbegrenzung. Vorsicht bei Messwertqualität, Netzverzögerungen, Konfigurationsfehlern und kritischen Lasten.

## 0.3.5b5 – Beta 5: optionale evcc-Ladestromsteuerung (2026-11-12)

- **Neu:** Optionale Anbindung an die bestehenden evcc-Entitäten von Home Assistant mit separatem Einrichtungsdialog, eigener ausdrücklicher Steuerfreigabe und Zielstromsensor.
- Automatische Anpassung des maximalen Ladestroms anhand des konservativen Viertelstundenbudgets. Stromsenkung unmittelbar, Erhöhung stufenweise nach stabiler Leistungsreserve.
- **Optional:** Ladepause unterhalb der dreiphasigen Mindestladeleistung und kontrollierte Wiederaufnahme (erst auf 6 A begrenzen, danach nach `smart` schalten).
- Sicherheitsmechanismen gegen veraltete/unvollständige Messwerte, ausbleibende Servicebestätigung, Änderungen durch externe Automationen oder manuelle Eingriffe sowie ungewollte Wiederaufnahme nach Reload.
- Bestehende Abschalt- und Wiedereinschaltfunktionen bleiben erhalten. evcc-Funktion muss bewusst eingerichtet und nach jedem Neustart/Reload erneut aktiviert werden.
- Deutsche und englische Beschriftungen und Hilfetexte für die neuen Optionen.
- **Tests:** 63 Logiktests und 14 Home-Assistant-Integrationstests in GitHub Actions bestanden. Zusätzlich acht interaktive Szenarien in separater Docker-HA-Instanz mit virtueller Wallbox erfolgreich geprüft, inklusive Ladepause, Neustart der Integration und externer Eingriffe.
- **Einschränkung:** Noch kein Test der tatsächlichen evcc-Netzwerkkommunikation oder einer echten Wallbox. Pilot/Prerelease, nicht für ungeprüften produktiven Betrieb.
- Installationshinweise für Home Assistant 2026.11 über den integrierten Marketplace aktualisiert.

## 0.3.5b4 – Beta 4: Deutschsprachige Einstellungen und Hilfetexte (2026-11-10)

- Einheitliche deutsche und englische Bezeichnungen für die Abschalt- und Wiedereinschaltoptionen.
- Erläuterungen direkt an allen Feldern der Erstkonfiguration und der Optionen (`data_description`).
- Zweiter Dialog mit Hinweis auf Watt, maximal zu erwartende Geräteleistung und mögliche Einschaltspitzen. Die ausgewählten Schalter werden im Beschreibungstext genannt.
- Übersetzungen unter `translations/de.json` und `translations/en.json` vollständig abgestimmt; `strings.json` als englische Quellvorlage.
- Keine Änderungen an der Abschalt-/Rückschaltlogik und den bestehenden Entitätskennungen.

## 0.3.5b3 – Beta 3: automatische Wiedereinschaltung (2026-11-05)

- **Optionale Rückschaltung:** V15 darf von ihm selbst abgeschaltete und bestätigt ausgeschaltete Schalter wieder einschalten, wenn die prognostizierte Viertelstundenlast und das begrenzte Restbudget dafür Raum lassen.
- Leistungsaufnahme **je Schalter** über einen zusätzlichen Schritt des Konfigurationsdialogs einstellbar.
- Konfigurierbare Mindestausschaltdauer, Dauer stabiler Leistungsreserve und zusätzlicher Watt-Puffer.
- Kein automatischer Einschaltvorgang innerhalb der letzten 90 Sekunden einer Viertelstunde.
- Nur ein Schalter gleichzeitig, Rückschaltung in umgekehrter Abschaltreihenfolge; nach jeder Rückschaltung mindestens 60 s Abstand.
- Keine Rückschaltung bei ungültigen Messwerten, fehlender Messabdeckung, Demo oder Probelauf; kein Einschalten fremd/manuell ausgeschalteter Geräte.
- Sicherheitsverhalten: Nach Neustart, Update oder Konfigurations-Reload wird die Live-Steuerung deaktiviert und die bisherige Abschalthistorie nicht rekonstruiert.
- Neuer Sensor „V15 Verwaltete Abschaltungen“; Diagnose um Rückschaltstatus erweitert. Alle früheren `unique_id` bleiben bestehen.
- Zusätzliche Unit-Tests für Rückschaltbedingungen und simulierte Schalterereignisse.
- Die automatische Rückschaltung ist **nicht** in Home Assistant praktisch verifiziert. Weiterhin öffentliche Beta, keine abrechnungsgenaue Leistungsbegrenzung.

## 0.3.5b2 – GitHub-Metadaten-Korrekturen (2026-11-04)

- Integration Manifest für HACS- und Hassfest-Prüfung korrekt sortiert und Repository-Links/Codeowner ergänzt.
- Regelungslogik unverändert gegenüber Beta 1.

## 0.3.5b1 – öffentliche Beta-Vorlage (2026-11-04)

- Projektstruktur für HACS und GitHub, Branding und Tests ergänzt.
- Viertelstunden- und Abschaltlogik aus 0.3.4 übernommen.

## 0.3.4

- Restbudget auf Grenzwert abzüglich Reserve begrenzt; Ausgabe bei ungenügender Messabdeckung unterdrückt.
