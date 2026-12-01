# Verwerkingsregister UBBC Bot

_Register van verwerkingsactiviteiten conform artikel 30 AVG. Laatst bijgewerkt:
2026-12-01._

Dit register beschrijft de verwerkingen van persoonsgegevens door de UBBC Bot.
De bijbehorende informatie voor betrokkenen staat in de
[privacyverklaring](privacy_statement.md).

## 1. Verwerkingsverantwoordelijke

- **Bedrijf:** Kitano ICT (handelsnaam: Utrecht Beer Buyers Club, UBBC)
- **Adres:** Weerschijnvlinder 16, 3544 DV Utrecht, Nederland
- **Telefoon:** +31 6 50691239
- **E-mail:** info [at] kitano [dot] nl
- **KVK:** 30197597
- **BTW:** NL001879397B69

## 2. Verwerkingsactiviteiten

### 2.1 Beheer van bestellingen en leveringen

| Onderdeel | Beschrijving |
|---|---|
| **Doel** | Leden in staat stellen samen bier te bestellen en leveringen te organiseren |
| **Grondslag** | Uitvoering van de overeenkomst / gerechtvaardigd belang van de groep |
| **Betrokkenen** | Leden (klanten) en gastgebruikers van UBBC |
| **Categorieën gegevens** | Telegram-ID, gebruikersnaam, voor- en achternaam, taalvoorkeur, optionele contactgegevens, bestelgeschiedenis |
| **Ontvangers** | Telegram (berichten), AWS (hosting/opslag) |
| **Bewaartermijn** | Profielgegevens zolang account actief; bestelgeschiedenis max. 8 jaar (prod) / 90 dagen (test), daarna automatische verwijdering (TTL). De 8 jaar volgt de wettelijke fiscale bewaarplicht voor administratie/betaalgegevens |

### 2.2 Betalingen en tegoeden

| Onderdeel | Beschrijving |
|---|---|
| **Doel** | Facturatie, registreren van betalingen en bijhouden van klanttegoeden |
| **Grondslag** | Uitvoering van de overeenkomst; waar van toepassing wettelijke (fiscale) bewaarplicht |
| **Betrokkenen** | Leden en gastgebruikers |
| **Categorieën gegevens** | Klant-ID, bedragen, betaal- en tegoedtransacties, tijdstippen |
| **Ontvangers** | AWS (opslag) |
| **Bewaartermijn** | Max. 8 jaar (prod) ter nakoming van de wettelijke fiscale bewaarplicht; daarna automatische verwijdering (TTL) |

### 2.3 Meldingen over nieuwe aanbiedingen

| Onderdeel | Beschrijving |
|---|---|
| **Doel** | Geïnteresseerde leden informeren over nieuwe aanbiedingen |
| **Grondslag** | Toestemming (opt-in via `/subscribe`, intrekbaar via `/unsubscribe`) |
| **Betrokkenen** | Leden die zich hebben aangemeld |
| **Categorieën gegevens** | Telegram-ID, abonnementsstatus |
| **Ontvangers** | Telegram |
| **Bewaartermijn** | Tot intrekking van de toestemming of verwijdering van het account |

### 2.4 Automatisch bestellen (BIN)

| Onderdeel | Beschrijving |
|---|---|
| **Doel** | Op opdracht van het lid automatisch bestellen zodra een aanbieding verschijnt die past bij een van de BIN-regels van het lid |
| **Grondslag** | Uitvoering van de overeenkomst (de regel is de opdracht van het lid; een BIN-bestelling is definitief) |
| **Betrokkenen** | Leden (klanten) en gastgebruikers (een gast krijgt alleen regels die de beheerder op verzoek aanmaakt) |
| **Categorieën gegevens** | Klant-ID; de BIN-regels: woorden, stijlen, inhoud, maximumprijs, aantal, de regel zoals getypt, wie hem toevoegde en wanneer, en een notitie van de beheerder over het verzoek; bij een bestelling de regel die bestelde |
| **Ontvangers** | AWS (opslag); de bestelling die een regel plaatst, wordt gemeld zoals elke andere bestelling (2.1) |
| **Bewaartermijn** | Tot het lid of de beheerder de regel verwijdert, of tot het account wordt verwijderd |

### 2.5 Foutmeldingen en ideeën

| Onderdeel | Beschrijving |
|---|---|
| **Doel** | Fouten in de bot herstellen en de bot verbeteren met meldingen (`/bug`) en ideeën (`/idea`) van leden |
| **Grondslag** | Gerechtvaardigd belang (een bot die werkt en verbetert); het lid stuurt de melding zelf |
| **Betrokkenen** | Goedgekeurde leden die een melding of idee sturen |
| **Categorieën gegevens** | Klant-ID, het soort (fout of idee), de tekst zoals gestuurd (zonder onzichtbare tekens, max. 800 tekens), het tijdstip, en de status (open, afgehandeld of afgewezen) met het tijdstip van afsluiten. De tekst komt niet in logbestanden |
| **Ontvangers** | AWS (opslag); de beheerder (in een bericht en met `/feedback`). Het lid kan de melding niet teruglezen, wel opvragen met `/my_data`; bij afhandelen of afwijzen krijgt het lid bericht met het begin van de tekst |
| **Bewaartermijn** | Tot de beheerder de melding verwijdert (ook afgesloten meldingen blijven tot dan bewaard), of tot het account wordt verwijderd |

## 3. Verwerkers

| Verwerker | Rol | Locatie |
|---|---|---|
| Amazon Web Services (AWS) | Hosting en opslag (Lambda, DynamoDB, S3, Parameter Store) | EU-regio |
| Telegram | Verzenden en ontvangen van berichten | Zie Telegram-privacybeleid |

Met verwerkers behoren verwerkersovereenkomsten te zijn gesloten; AWS biedt
hiervoor een standaard Data Processing Addendum.

## 4. Doorgifte buiten de EER

Opslag vindt plaats in een AWS-regio binnen de EU. Telegram verwerkt berichten
mogelijk buiten de EER; dit is inherent aan het gebruik van Telegram als
communicatiekanaal.

## 5. Technische en organisatorische maatregelen

- Versleutelde opslag (DynamoDB/S3 encryptie) en versleutelde secrets in SSM.
- Toegang volgens minimale rechten (per functie afgebakende IAM-rechten).
- Validatie van binnenkomende webhooks (secret token).
- Beperkte toegang: alleen de beheerder en de bot.

## 6. Rechten van betrokkenen

Inzage, correctie, verwijdering, beperking, bezwaar en intrekken van
toestemming. Zie de [privacyverklaring](privacy_statement.md) voor de
procedure. Bij verwijdering worden identificeerbare gegevens gewist of
gepseudonimiseerd; transactiegegevens kunnen geanonimiseerd bewaard blijven.

## 7. Aandachtspunten / openstaand

- Een geautomatiseerde verwijder-/anonimiseerflow ("recht op vergetelheid") is
  nog niet geïmplementeerd; verwijdering gebeurt nu op verzoek, handmatig.
- Logs kunnen namen bevatten; het terugdringen hiervan staat op de planning.