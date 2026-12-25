# Husboken för Home Assistant

Dela valda mätvärden från Home Assistant och låt Husboken styra de funktioner du godkänner. Home Assistant ansluter till Husboken över HTTPS, normalt var 30:e sekund. Du kan också synkronisera direkt med **Sync now**.

## Installera eller uppdatera

1. Öppna **Settings → Marketplace → Add from link** i Home Assistant.
2. Ange `kallteknik/husboken-ha` och välj **Add**. Välj **Integration** om Marketplace frågar efter typ.
3. Öppna **Husboken**, välj **Install** och följ uppmaningen om omstart. Kommande versioner visas under **Settings → Updates** när Marketplace hittat dem.
4. Vid en ny installation öppnar du **Settings → Devices & services → Add integration → Husboken**. Har du redan en anslutning öppnar du i stället **Husboken → Configure** där.

För manuell installation kopierar du mappen `custom_components/husboken` från releasen till Home Assistants konfigurationsmapp. Starta sedan om Home Assistant och följ steg 4.

## Anslut och välj vad som delas

1. Som ägare i Husboken går du till **Konto → Husböcker → Inställningar → Home Assistant** och skapar en anslutningsnyckel. Använd nyckeln och HTTPS-adressen till mottagaren i HA. Nyckeln gäller den valda Husboken.
2. I dialogen **Share data with Husboken** väljer du entiteter under **Upload devices** för avläsning och under **Allow control of devices** för styrning. I v0.2.4 heter motsvarande fält **Share readings** och **Allow control**.
3. På nästa sida kan du bocka av en vald entitet för att pausa läsning eller styrning. Valet finns kvar och kan aktiveras igen.
4. Spara, öppna Husbokens tjänst i HA och välj **Sync now**. Kontrollera **Connection** och **Last contact**.

## Överför kameraoriginal till en nätverksdisk

Öppna **Settings → Devices & services → Husboken → Configure**. Aktivera **Överför originalbilder och originalfilmer** och ange sökvägen där HA har monterat nätverksdelningen. För Asus-disken är den föreslagna sökvägen `/share/HusbokenHa`. Bilderna sparas direkt i `/share/HusbokenHa`, som på Asus-disken motsvarar delningen `HusbokenOrginal`. Bilder som redan sparats i en undermapp ligger kvar där. Från v0.2.10 överförs även originalen till kamerafilmer som sparats på objekt i Husboken.

Från v0.2.12 hämtas även filer som en Husboksägare laddar upp via **Ladda upp filer** på sidan **Lagring**. De kan hämtas vid nästa överföringssynk och sparas i samma nätverksdelning. Kameraoriginal på objekt har kvar sin väntetid på 12 timmar. Överföringsstatus visas tillsammans med statusen för kameraoriginal.

Integrationen kontrollerar från Home Assistants egen körmiljö att sökvägen finns på en skrivbar SMB- eller NFS-delning. Vid frånkoppling, full disk eller avbruten hämtning försöker HA igen automatiskt. Har samma fil redan sparats verifieras storlek och SHA-256 före kvittensen. Vid en namnkonflikt bevaras filen som redan ligger på disken. Överföringen körs i bakgrunden medan mätvärden och styrning synkas som vanligt.

Från v0.2.11 skickar integrationen överföringsfel till gruppen **Filöverföring** i Husbokens systemlogg. Om nätverket är nere skickas sparade felrapporter när kontakten återkommer.

På Husbokens tjänstesida i HA visas **Senaste lyckade överföring** med tid och filnamn och **Senaste överföringsfel** med felmeddelande och tid. Vid namnkonflikt kan du flytta eller byta namn på filen som redan ligger på disken om det väntande originalet ska sparas där.

## Koppla och använd i Husboken

Under **Home Assistant → Kopplingspunkter** väljer du källa och eventuellt visningsnamn. De fem fasta punkterna har full historik. Under **Lägg till kopplingspunkt** skapar du valfria punkter för mätvärden, Av/På-status, justerbara värden, justerbart Av/På eller körning av automationer och skript.

- **Mätvärden.** Den infällda raden visar senaste värdet. Öppna raden för källa, enhet, mättid och historikval där det är tillgängligt. För valfria punkter med avläsning är **Spara historik** av som standard. Historiken sparas per kopplingspunkt och finns kvar vid källbyte.
- **Styrning.** Skicka det önskade värdet eller läget från punkten. HA hämtar begäran vid nästa synk och kontrollerar att den fortfarande är tillåten. Kvittensen och det återlästa värdet visas separat. Automationer startas med sina villkor aktiva. Från v0.2.6 stöds också uttryckliga På- och Av-kommandon till input_boolean. Läsning och styrning kan delas och pausas separat.
- **Termostat.** Från v0.2.4 kan en termostat med ett enskilt temperaturbörvärde väljas som källa för **Justerbart värde**. Med stöd för termostatstyrning på webbservern visas **Inställd temperatur**, och **Önskad temperatur** förifylls från det återlästa börvärdet när värdet passar termostatens intervall och steg. Kommandot ändrar börvärdet med samma driftläge.
- **Paus och översikt.** En pausad behörighet visas som **Delning pausad** i Husboken. Efter återaktivering används den sparade källan igen. I HA visar sensorn **Connection point overview** antalet kopplade punkter. Alla punkter med status och källa finns i sensorattributet `points`.

För att kontrollera anslutningen från Husboken väljer du **Skicka testnotis till HA**, kör **Sync now** och kontrollerar att notisen visas i HA och kvitteras som **Notis visad** i Husboken.

## Senast skickade värden i HA

Från v0.2.5 visas en rad per vald avläsning under **Sensors** på Husbokens tjänstesida. Värdet uppdateras efter en lyckad synk. Öppna radens detaljer för mättid, pausstatus och originalsensorns ID och länk. En pausad rad behåller sitt senaste skickade värde.

För en klickbar lista direkt i en HA-dashboard kan du lägga till ett Markdown-kort och klistra in följande kortkonfiguration i kodredigeraren. Kortet visar uppladdade värden från Husbokens sensoröversikter och öppnar originalentiteten när du klickar på ett namn.

```yaml
type: markdown
title: Husboken – senast skickade värden
content: |
  {% for item in states.sensor if 'last_sent_reading' in item.attributes %}
  - [{{ item.name | replace('[', '&#91;') | replace(']', '&#93;') }}]({{ item.attributes.source_link }}) · {{ item.state }} {{ item.attributes.unit_of_measurement | default('') }}{% if item.attributes.sharing_paused %} · Pausad{% endif %}
  {% else %}
  Inga sensorer valda för uppladdning.
  {% endfor %}
```
