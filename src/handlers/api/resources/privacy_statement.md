# Privacyverklaring UBBC Bot

_Laatst bijgewerkt: 2026-12-01_

De UBBC Bot is een Telegram-bot waarmee leden van UBBC gezamenlijk bier
bestellen. Deze verklaring legt uit welke persoonsgegevens de bot verwerkt,
waarom, hoe lang, en welke rechten je hebt. De verwerking valt onder de
Algemene Verordening Gegevensbescherming (AVG).

## Verwerkingsverantwoordelijke

De verwerkingsverantwoordelijke is het bedrijf dat handelt onder de naam
Utrecht Beer Buyers Club (UBBC):

- **Bedrijf:** Kitano ICT (handelsnaam: Utrecht Beer Buyers Club, UBBC)
- **Adres:** Weerschijnvlinder 16, 3544 DV Utrecht, Nederland
- **Telefoon:** +31 6 50691239
- **E-mail:** info [at] kitano [dot] nl
- **KVK:** 30197597
- **BTW:** NL001879397B69

## Welke gegevens we verwerken

Wanneer je de bot gebruikt, verwerken we:

| Gegeven | Herkomst | Doel |
|---|---|---|
| Telegram-gebruikers-ID | Telegram | Je herkennen en berichten kunnen sturen |
| Telegram-gebruikersnaam (@...) | Telegram | Identificatie en contact door de beheerder |
| Voornaam en achternaam | Telegram / door beheerder ingevoerd | Bestellingen en leveringen koppelen aan een persoon |
| Taalvoorkeur | Telegram | Berichten in de juiste taal weergeven |
| Contactgegevens (optioneel) | Door beheerder ingevoerd | Contact bij gastgebruikers zonder Telegram |
| Bestel- en betaalgeschiedenis | Jouw gebruik van de bot | Bestellingen, levering, facturatie en tegoeden |
| BIN-regels: je aankoopvoorkeuren (woorden, stijlen, inhoud, maximumprijs, aantal) en een notitie van de beheerder over je verzoek | Jijzelf, of de beheerder op jouw verzoek | Automatisch bestellen zodra een passende aanbieding verschijnt |
| Foutmeldingen en ideeën die je stuurt (`/bug`, `/idea`): de tekst, het soort en het tijdstip | Jijzelf | Fouten in de bot herstellen en de bot verbeteren |
| Tijdstip van je laatste gegevensexport | Jouw gebruik van de bot | Het aantal exports beperken tot één per 30 dagen |
| Telegram-gebruikers-ID in technische logbestanden | Telegram | Foutopsporing en beveiliging (geen namen, gebruikersnamen of ingevoerde tekst) |

De ophaal-/leverlocatie die de bot gebruikt is een vaste, gedeelde locatie voor
de groep en is **geen** persoonsgegeven.

We verwerken **geen** bijzondere categorieën van persoonsgegevens.

## Doeleinden en grondslag

- **Uitvoeren van bestellingen en leveringen** (grondslag: uitvoering van de
  overeenkomst / gerechtvaardigd belang van de groep om samen in te kopen).
- **Betalingen en tegoeden bijhouden** (grondslag: uitvoering van de
  overeenkomst; voor zover een fiscale bewaarplicht geldt: wettelijke
  verplichting).
- **Meldingen over nieuwe aanbiedingen** — alleen als je je hebt aangemeld
  (grondslag: toestemming; je kunt je altijd afmelden met `/unsubscribe`).
- **Automatisch bestellen (BIN)** op jouw eigen opdracht: zodra een aanbieding
  verschijnt die past bij een van je BIN-regels, bestelt de bot die voor je
  (grondslag: uitvoering van de overeenkomst). Een BIN-bestelling is definitief.
  Hoe BIN werkt, staat in de [uitleg over BIN](bin-help) (ook via `/bin_help`).
- **Foutmeldingen en ideeën** die je zelf stuurt met `/bug` of `/idea`: alleen
  de beheerder leest ze, om de bot te herstellen en te verbeteren (grondslag:
  gerechtvaardigd belang). Zet er geen gegevens van anderen in.

## Zichtbaarheid in de groep

Bij een bestelling kan in de groepschat een melding verschijnen in de vorm
"Voornaam L. bestelde N× product". Je voornaam en eerste letter van je
achternaam zijn daarmee zichtbaar voor andere groepsleden. Een BIN-bestelling
wordt gemeld zoals elke andere bestelling; je BIN-regels zelf zijn alleen
zichtbaar voor jou en de beheerder.

## Ontvangers en verwerkers

- **Telegram** — voor het versturen en ontvangen van berichten.
- **Amazon Web Services (AWS)** — voor hosting en opslag (Lambda, DynamoDB, S3,
  Parameter Store). Gegevens worden opgeslagen in een AWS-regio binnen de EU.

We verkopen je gegevens niet en delen ze niet met andere derden voor
marketingdoeleinden.

## Bewaartermijn

- **Bestel- en transactiegeschiedenis:** maximaal 8 jaar in de
  productieomgeving (testomgeving: 90 dagen), waarna gegevens automatisch
  worden verwijderd. Deze termijn is gekozen om te voldoen aan de wettelijke
  fiscale bewaarplicht voor administratie en betaalgegevens.
- **Profielgegevens** worden bewaard zolang je account actief is en worden op
  verzoek verwijderd (zie hieronder).
- **BIN-regels** worden bewaard tot jij of de beheerder ze verwijdert, of tot je
  account wordt verwijderd.
- **Foutmeldingen en ideeën** worden bewaard tot de beheerder ze verwijdert, of
  tot je account wordt verwijderd. Wordt je melding of idee afgehandeld of
  afgewezen, dan krijg je daarover bericht.
- **Technische logbestanden** (met je Telegram-gebruikers-ID) worden maximaal
  7 dagen bewaard.

## Jouw rechten

Je hebt het recht op inzage, correctie, verwijdering ("recht op vergetelheid"),
beperking en bezwaar. Ook kun je je toestemming voor meldingen op elk moment
intrekken.

- **Afmelden voor meldingen:** stuur `/unsubscribe` naar de bot.
- **Inzage via de bot:** stuur `/my_data` naar de bot (voor goedgekeurde
  gebruikers). Je ontvangt in je privéchat een zipbestand met JSON-bestanden met
  alle gegevens die we van je hebben: je profiel, bestellingen, tegoed,
  aankoopgeschiedenis, BIN-regels en je foutmeldingen en ideeën. Dit kan één
  keer per 30 dagen. Het bestand wordt na ongeveer een uur uit de chat verwijderd; bewaar het dus
  direct als je het wilt houden.
- **BIN-regels:** stuur `/bin` naar de bot om je regels weer te geven en ze met
  de 🗑-knop te verwijderen.
- **Inzage, correctie of verwijdering:** neem contact op via het adres
  hierboven. Je verzoek is kosteloos. Om te controleren dat het van jou komt,
  vragen we je je Telegram-gebruikersnaam te noemen en het verzoek vanuit je
  Telegram-account te bevestigen. We reageren binnen een maand. Bij
  verwijdering wordt je klantrecord (naam, gebruikersnaam, contactgegevens en
  taalvoorkeur) volledig gewist, net als je BIN-regels en je foutmeldingen en
  ideeën. Staat er nog een
  bestelling open, of moet je nog een betaling aan ons doen, dan hebben we je
  gegevens nog nodig om de overeenkomst uit te voeren. We stellen de
  verwijdering dan uit en laten je
  weten wat er nog openstaat. Zodra alles is afgehandeld, wissen we je
  klantrecord alsnog. Bestel-, betaal- en tegoedgegevens blijven daarna tot 8
  jaar bewaard voor de fiscale bewaarplicht, zonder naam of andere gegevens
  waarmee de bot jou kan herkennen. Gebruik je de bot daarna opnieuw, dan word
  je als nieuwe gebruiker geregistreerd.
- **Klacht:** je kunt een klacht indienen bij de Autoriteit Persoonsgegevens
  ([autoriteitpersoonsgegevens.nl](https://autoriteitpersoonsgegevens.nl)).

## Beveiliging

Gegevens worden versleuteld opgeslagen en de toegang is beperkt tot de beheerder
en de bot zelf, volgens het principe van minimale rechten. Secrets (zoals
tokens) worden apart en versleuteld bewaard.

Exports van bestelgegevens worden alleen naar de privéchat van de beheerder
gestuurd en na een uur uit die chat verwijderd. Een kopie die de beheerder zelf
heeft gedownload valt onder de zorg van de beheerder.

## Wijzigingen

Deze verklaring kan worden aangepast als de werking van de bot verandert. De
datum bovenaan geeft de laatste wijziging aan.
