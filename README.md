# Haushaltsplaner

App für Home Assistant: Rezepte sammeln, daraus einen Wochenplan machen und mit einer gemeinsamen Liste einkaufen. Alle Personen teilen denselben Stand.

## Installieren

In Home Assistant im App-Store dieses Repository als Quelle hinzufügen und "Haushaltsplaner" installieren.

## Daten

Hier liegt nur das Programm. Rezepte, Pläne und Listen werden in Home Assistant gespeichert (`/data` der App) und gehören nicht in dieses Repository.

## Zugang von außen

Port 8080 ist für einen Cloudflare-Tunnel gedacht und antwortet nur mit gültiger Anmeldung über Cloudflare Access, sonst mit 403. Dafür `access_team` und `access_aud` eintragen. Ohne diese Angaben bleibt er gesperrt. `email_ich` ist die Adresse der Person, die auch von außen das Rezeptbuch ändern darf. Der Zugang über Home Assistant gilt als dieselbe Person.

## Neue Version

1. In `haushaltsplaner/config.yaml` die `version` erhöhen.
2. In `haushaltsplaner/CHANGELOG.md` oben einen Abschnitt `## 1.1.0 (TT.MM.JJJJ)` ergänzen.
3. Auf `main` hochladen. Tag und Release legt GitHub dann automatisch an.
