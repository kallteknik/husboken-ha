# Husboken för Home Assistant

I utvecklingsversionen öppnar du integrationens inställningar och väljer **Dela med Husboken**. Välj vilka entiteter Husboken får läsa och styra. På nästa sida kan du avmarkera en entitet för att pausa den utan att ta bort valet. Välj sedan vilken kopplingspunkt en entitet används för i Husboken.

Den skrivskyddade kopplingsöversikten väntar på att Husbokens webbprojekt skickar fältet `point_statuses` i svaret på ordinarie `sync_v1`. Fältet ska innehålla samtliga kopplingspunkter som en lista med `id`, `status` (`connected`, `not_connected` eller `paused`) och, när känd, `source`. För att webbprojektet ska kunna skilja paus från en tillfälligt otillgänglig entitet behöver nästa protokolländring även rapportera pausad läsning och styrning separat från den aktiva katalogen.

Version 0.1.0 är en provversion som har installerats och testats på Home Assistant OS 18.5 med Core 2026.12.0. Den använder Husbokens befintliga HA-mottagare och behöver ingen ny databasmigrering.

## Installera via Marketplace

I Home Assistant 2026.11 eller senare öppnar du **Settings → Marketplace → Add from link**. Ange `kallteknik/husboken-ha` och välj **Add**. Välj **Integration** om Marketplace frågar efter typ. Öppna **Husboken**, välj **Install** och följ eventuell uppmaning att starta om Home Assistant. Kontrollera under **Marketplace → Installed** att Husboken finns med.

I Home Assistant 2026.10 eller äldre öppnar du **HACS → ⋮ → Custom repositories**, lägger till samma repo som **Integration** och väljer **Download** på Husbokens sida. Starta sedan om Home Assistant.

Vid en ny installation följer du steg 3–6 nedan. Om Husboken redan är konfigurerad behåller du den befintliga anslutningen i **Devices & services**. Kontrollera att sensorvalet finns kvar och följ steg 5–6 för att verifiera båda riktningarna.

## Installera på Home Assistant OS

1. Pausa eventuella automatiska körningar av det tidigare YAML-testet. Det manuella testpaketet kan ligga kvar, men kör inte dess notisskript samtidigt som integrationen.
2. Kopiera mappen `custom_components/husboken` till HA:s konfigurationsmapp så att manifestet ligger i `/config/custom_components/husboken/manifest.json`. Om File editor visar `/homeassistant` som konfigurationsmapp använder du `/homeassistant/custom_components/husboken/` där.
3. Starta om Home Assistant. Öppna **Settings → Devices & services → Add integration** och välj **Husboken**.
4. Ange mottagarens HTTPS-adress, normalt `https://hb.kallteknik.se/ha-sensor.php`, och den aktiva anslutningsnyckeln från Husboken. Välj först en enhet och därefter en temperatursensor. En lokal testautomation är valfri. Välj i så fall en automation som bara gör en ofarlig teståtgärd.
5. Öppna Husbokens tjänst i HA och tryck **Synka nu**. Kontrollera **Anslutning** och **Senaste kontakt**. Ladda om HA-testvyn i Husboken och kontrollera temperaturvärdet.
6. Klicka på **Skicka testnotis till HA** i Husboken. Vänta upp till 30 sekunder eller tryck **Synka nu**. Kontrollera notisen i HA och **Notis visad** i Husboken. Om du valde en testautomation kontrollerar du dess eventuella körning separat i automationens spår.

## Provversionens omfattning

I den publicerade versionen 0.1.0 delas en temperatursensor per anslutning. Utvecklingsversionen låter dig välja upp till fyra extra temperatursensorer i integrationens inställningar under **Devices & services**. Sensorerna kan tillhöra olika HA-enheter och behöver ha enhetsklassen temperatur. I Husboken kopplas de till Innetemperatur, Utetemperatur och Extra temperatur 1–3 när respektive kopplingspunkt finns i webbgränssnittet.

Integrationen hämtar köade testnotiser ungefär var 30:e sekund och skickar nya temperaturavläsningar när de ändras. En godkänd testautomation kan startas i samband med testnotisen. HA kontrollerar automationens villkor. Husbokens kvittens avser notisen och bekräftar inte att automationen körde klart.

Håll nyckeln privat. Vid ny nyckel behöver du i denna provversion ta bort anslutningen från HA och lägga till den på nytt. Inga nycklar följer med paketet.

### Kopplingspunkter i Husboken (0.2.0)

Uppdatera Husbokens webbprojekt med databasmigration 039 innan du aktiverar den nya synkningen. Öppna integrationens inställningar i Home Assistant. Välj vilka entiteter som får delas under **Dela mätvärden** och vilka som får styras under **Tillåt styrning från Husboken**. Om du bara vill dela energi eller effekt kan du välja strecket som första enhet. Befintliga temperaturval följer med vid uppgradering.

Kör **Sync now**. Öppna sedan **Konto → Husböcker → Inställningar → Home Assistant → Kopplingspunkter** i Husboken. Välj källor och provkör en tillåten funktion. Kontrollera kvittensen och eventuellt återläst värde efter nästa synkronisering.
