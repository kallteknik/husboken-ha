# Husboken för Home Assistant

Version 0.1.0 är en provversion som har installerats och testats på Home Assistant OS 18.5 med Core 2026.12.0. Den använder Husbokens befintliga HA-mottagare och behöver ingen ny databasmigrering.

## Installera via HACS

När det publika GitHub-repot är tillgängligt öppnar du **HACS → ⋮ → Custom repositories**. Lägg till repots adress, välj **Integration**, öppna **Husboken** i HACS och välj **Download**. Starta sedan om Home Assistant och följ steg 3–6 nedan.

Om Husboken redan är installerad manuellt ska HACS använda samma domän, `husboken`, och samma mapp i `custom_components`. Behåll den befintliga anslutningen i **Devices & services** och kontrollera efter omstart att sensorvalet finns kvar och att **Synka nu** fungerar.

## Installera på Home Assistant OS

1. Pausa eventuella automatiska körningar av det tidigare YAML-testet. Det manuella testpaketet kan ligga kvar, men kör inte dess notisskript samtidigt som integrationen.
2. Kopiera mappen `custom_components/husboken` till HA:s konfigurationsmapp så att manifestet ligger i `/config/custom_components/husboken/manifest.json`. Om File editor visar `/homeassistant` som konfigurationsmapp använder du `/homeassistant/custom_components/husboken/` där.
3. Starta om Home Assistant. Öppna **Settings → Devices & services → Add integration** och välj **Husboken**.
4. Ange mottagarens HTTPS-adress, normalt `https://hb.kallteknik.se/ha-sensor.php`, och den aktiva anslutningsnyckeln från Husboken. Välj först en enhet och därefter en temperatursensor. En lokal testautomation är valfri. Välj i så fall en automation som bara gör en ofarlig teståtgärd.
5. Öppna Husbokens tjänst i HA och tryck **Synka nu**. Kontrollera **Anslutning** och **Senaste kontakt**. Ladda om HA-testvyn i Husboken och kontrollera temperaturvärdet.
6. Klicka på **Skicka testnotis till HA** i Husboken. Vänta upp till 30 sekunder eller tryck **Synka nu**. Kontrollera notisen i HA och **Notis visad** i Husboken. Om du valde en testautomation kontrollerar du dess eventuella körning separat i automationens spår.

## Provversionens omfattning

En temperatursensor delas per anslutning. Den behöver tillhöra en HA-enhet och ha enhetsklassen temperatur. Integrationens inställningar i **Devices & services** låter dig byta sensor och testautomation.

Integrationen hämtar köade testnotiser ungefär var 30:e sekund och skickar endast en ny temperaturavläsning när den har ändrats. En godkänd testautomation kan startas i samband med testnotisen. HA kontrollerar automationens villkor. Husbokens kvittens avser notisen och bekräftar inte att automationen körde klart.

Håll nyckeln privat. Vid ny nyckel behöver du i denna provversion ta bort anslutningen från HA och lägga till den på nytt. Inga nycklar följer med paketet.

## Publicera första versionen

Använd ett separat publikt GitHub-repo för den här mappens innehåll. Filerna `hacs.json`, `README.md` och `LICENSE` hör till repots rot. Lägg till repobeskrivning och ämnesord på GitHub. Fyll i underhållarens GitHub-namn i `codeowners` och adressen till repots ärenden i `issue_tracker` i integrationens `manifest.json`.

Skapa en GitHub-release med taggen `v0.1.0`. Prova installation via **Custom repositories** på en HA-instans och verifiera anslutning, sensorvärde och testnotis. Kontrollera vid nästa release att HACS kan uppdatera integrationen och behålla dess inställningar.
