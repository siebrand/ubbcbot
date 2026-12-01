# Ontwerp: aanbieding splitsen en dozen verplaatsen

Status: gebouwd (OS-1 tot en met OS-13); de handmatige controle op de test-stack staat nog open. Verwijs in code en tests naar dit document met de stapnummers (OS-n).

## Aanleiding

Twee situaties na het bestellen bij de groothandel:

- **A. Gesplitste levering** (`/split_offer`). Een aanbieding (bijvoorbeeld "Duo A+B") wordt in twee delen geleverd
  en afgerekend. Iedere besteller krijgt beide delen in hetzelfde aantal. Er komt een kopie met dezelfde bestellers;
  naam, prijs en beschrijving van origineel en kopie worden allebei aangepast.
- **B. Onvolledige levering** (`/move_boxes`). De aanbieding bestaat uit meerdere items en niet van alle items is
  evenveel geleverd. De laatst aangemaakte dozen, met hun bestellingen, gaan naar een kopie. Naam, prijs en
  beschrijving van origineel en kopie worden allebei aangepast.

## Feiten uit de code waarop dit ontwerp steunt

- Een aanbieding krijgt nooit de status `ordered`: bestelde dozen hebben de status `ordered`, de aanbieding blijft
  `active` of `sold_out`. `BoxStatusManager.update_offer_status_after_change` rekent de status na elke levering
  opnieuw uit: een geleverde doos met ruimte maakt de aanbieding `active`.
- `GET /offers` geeft alleen aanbiedingen met status `active` weer.
- `ImageStore.delete_offer_images` verwijdert alles onder het S3-prefix van het `offer_id`.
- Een prijswijziging van een aanbieding (`/update_offer_price`) verandert de bestellingen niet: elke bestelling heeft
  eigen `unit_price` en `total_price`. `OrderRepository.price_item` geeft een bestelling voorwaardelijk een nieuwe prijs.
- Het betaalverzoek (`delivery_overview_handler.py`) neemt bestellingen in `labeling_completed` en zet ze op
  `awaiting_payment`. Vanaf dan ligt het bedrag vast.
- Transacties van meer dan 100 items worden geweigerd, zoals in `OrderRepository` bij het terugdraaien van een levering.

## Uitgangspunten

- **D1. Drie fasen: structuur, bewerken, afronden.** Fase 1 schrijft in één transactie de kopie met haar dozen en
  bestellingen (A) of verplaatst de dozen (B). Fase 2 is een splitsscherm waarin de admin naam, prijs en beschrijving
  van beide aanbiedingen aanpast. Fase 3 ("Afronden") geeft de betrokken bestellingen hun nieuwe prijs, informeert de
  klanten en sluit de splitsing af. Zo hoeft er geen halfingevulde invoer (zes velden, waarvan twee lange
  HTML-beschrijvingen) in een edit context te staan.
- **D2. Tot het afronden verandert er financieel niets.** Bij A krijgen de gekopieerde bestellingen in fase 1 prijs
  €0; bij B houden de verplaatste bestellingen hun oude prijs. Wat een klant vóór de splitsing betaalde, is dus steeds
  de som van de betrokken bestellingen van beide aanbiedingen. Dat is de "was"-prijs in het klantbericht, zonder
  momentopname. Een afgebroken splitsing laat geen verkeerde bedragen achter. (Een klant kan in `/my_orders` tijdelijk
  een bestelling van €0 zien; fase 2 duurt minuten.)
- **D3. Alleen de bestelde dozen doen mee.** De splitsing gaat over de dozen met status `ordered` op het moment van
  fase 1. Eerder geleverde rondes van dezelfde aanbieding blijven ongemoeid en krijgen geen nieuwe prijs.
- **D4. De splitsing staat op de aanbiedingen.** Nieuwe velden op `Offer`:
  - `split_kind: str | None`: `"copy"` (A) of `"move"` (B)
  - `split_partner: int | None`: het `offer_id` van de andere aanbieding
  - `split_role: str | None`: `"original"` of `"copy"`
  - `split_pending: bool`: true van fase 1 tot en met afronden of annuleren
  - `split_box_ids: list[str]`: op het origineel de betrokken dozen die bij het origineel blijven (A: alle bestelde
    dozen; B: de bestelde dozen die niet verplaatst zijn). Alle dozen van de kopie zijn betrokken.

  Na het afronden blijven `split_kind`, `split_partner` en `split_role` staan (herkomst van de kopie);
  `split_pending` gaat uit en `split_box_ids` wordt leeg. Een aanbieding met `split_pending` kan niet opnieuw
  gesplitst worden; een eerder afgeronde splitsing staat een nieuwe niet in de weg.
- **D5. Voorwaarden voor fase 1.** Status `active` of `sold_out`. Geen doos `open` of `full` (er komen dan geen
  nieuwe bestellingen bij tijdens de splitsing; de admin zet de aanbieding eerst uitverkocht of verwijdert de lege
  open doos). Minstens één doos `ordered`, en alle niet-geannuleerde bestellingen in die dozen zijn `ordered`.
  Bij B: `1 <= aantal < aantal bestelde dozen`, zodat er in beide aanbiedingen minstens één bestelde doos zit.
- **D6. Kopie.** Nieuw `offer_id` via `system_repo.get_next_id("offer_id")`; dezelfde leverancier, doosgrootte,
  `max_quantity` en status als het origineel; naam, prijs en beschrijving eerst gelijk aan het origineel;
  `bin_skip` leeg. De kopie wordt nooit gepubliceerd: geen BIN, geen abonneebericht, geen groepsaankondiging. Na
  levering volgt de status van de kopie de gewone regel: een geleverde doos met ruimte maakt haar `active`, dus
  bestelbaar en zichtbaar in `/list_offers` en `GET /offers`, net als restvoorraad van elke andere aanbieding.
- **D7. Bestellingen kopiëren (A).** Per bestelde doos van het origineel een nieuwe doos (zelfde `max_capacity`,
  `current_quantity`, status `ordered`, `created_at`). Per bestelling in die doos een nieuwe bestelling in de
  bijbehorende nieuwe doos: zelfde klant, aantal, status, `placed_by_admin`, `bin_rule_id` en `created_at` (de
  leveringsverdeling werkt op volgorde); `unit_price` en `total_price` 0 (D2), `credit_applied` 0, `payment_link` leeg,
  `received_quantity` 0. Geannuleerde bestellingen worden niet gekopieerd. Geen `ORDER_CREATED`-gebeurtenis: de
  rapportage zou de omzet anders dubbel tellen.
- **D8. Dozen verplaatsen (B).** De laatste `n` bestelde dozen op `created_at` krijgen het `offer_id` van de kopie,
  net als alle bestellingen erin (ook geannuleerde: een bestelling hoort bij de aanbieding van haar doos). Hele dozen,
  geen bestellingen herverdelen: de dozen moeten blijven kloppen met wat bij de groothandel besteld is. Geen nieuwe
  dozen, geen nieuwe bestellingen, geen gebeurtenissen.
- **D9. Afbeeldingen.** Omdat `delete_offer_images` alles onder het prefix van een `offer_id` wist, krijgt de kopie
  eigen kopieën van de afbeeldingen onder haar eigen prefix, geen verwijzingen naar die van het origineel. Het kopiëren
  gebeurt na de transactie van fase 1; mislukt het, dan heeft de kopie geen afbeeldingen en meldt de admin dat (de
  splitsing gaat door).
- **D10. Nieuwe prijs bij afronden.** Elke niet-geannuleerde bestelling in een betrokken doos (D4) krijgt
  `unit_price = prijs van haar aanbieding` en `total_price = unit_price × quantity`, via `price_item` (voorwaarde:
  status, aantal en krediet zoals gelezen). Toegestaan tot en met `labeling_completed`; een bestelling in
  `awaiting_payment` of later laat het afronden weigeren, met die bestelling in de foutmelding. Bijwerken mag in delen
  van hoogstens 100 items: dezelfde prijs opnieuw schrijven is onschadelijk, dus herhalen na een fout is veilig.
  `split_pending` gaat pas uit als alle prijzen geschreven zijn.
- **D11. Transactiegrootte.** Fase 1 en annuleren zijn elk één transactie. Meer dan 100 items: weigeren met een
  melding, zoals bij het terugdraaien van een levering. Bij A is dat 2 + dozen + bestellingen, bij B 2 + verplaatste
  dozen + hun bestellingen.
- **D12. Annuleren.** Tot het afronden kan de admin de splitsing ongedaan maken, in één transactie, alleen zolang
  de betrokken bestellingen nog `ordered` zijn: bij A de kopie, haar dozen en bestellingen verwijderen; bij B de dozen
  en bestellingen terug naar het origineel en de kopie verwijderen. Daarna de afbeeldingen van de kopie wissen en de
  splitsvelden van het origineel leegmaken. Namen, prijzen en beschrijvingen die in fase 2 op het origineel zijn
  veranderd, blijven veranderd; het annuleerbericht zegt dat.
- **D13. Betaalverzoek wacht.** Zolang `split_pending` aan staat, neemt het betaalverzoek de bestellingen van beide
  aanbiedingen niet mee: hun prijs is nog niet definitief. Het overzicht zegt welke aanbiedingen het oversloeg.
  Leveren en labelen kan wel.
- **D14. Bewerken in fase 2 zonder aankondigingen bij te werken.** Het splitsscherm heeft eigen prompts
  (`split_name`, `split_price`, `split_description`) die alleen de aanbieding bijwerken, zonder
  `sync_offer_messages`: de aanbieding neemt geen bestellingen meer aan, en een gewijzigde prijs in een oude groepspost
  verwart. Validatie hergebruikt `clean_offer_name`, `_validate_offer_name`, `entities_to_html` en
  `_validate_html_content`. Een prompt voor een aanbieding zonder `split_pending` (splitsing intussen afgerond of
  geannuleerd) doet niets en zegt dat.

## Notificaties

- **N1. Eén bericht per klant, alleen als er iets verandert.** Bij afronden gaat per klant met een niet-geannuleerde
  betrokken bestelling hoogstens één bericht. Geen bericht als voor die klant naam en totaalbedrag gelijk blijven.
- **N2. Inhoud.** Per klant: wat die had (oude naam, aantal, totaal: D2) en wat die nu heeft, per aanbieding naam,
  aantal en prijs, en het nieuwe totaal met "was €…". Bij A met de reden "wordt in twee delen geleverd", bij B
  "niet alles is geleverd". Een klant die bij B niet verplaatst is, maar van wie de naam of prijs van het origineel
  veranderde, krijgt een bericht met alleen dat.
- **N3. Pas na het schrijven.** Berichten gaan na geslaagd afronden. Een mislukt bericht wordt gelogd (zonder
  persoonsgegevens) en draait niets terug, zoals `WholesalerDeliveryService._tell_customers`.
- **N4. Keuze van de admin.** Het splitsscherm heeft "Afronden en klanten informeren" en "Afronden zonder bericht".
- **N5. Via `_notify_customer`.** Gasten worden overgeslagen en elke klant krijgt het bericht in de eigen taal. Namen
  van aanbiedingen gaan door `_escape_html`.
- **N6. Geen groepsbericht, geen abonneebericht, geen BIN** (D6, D14).
- **N7. Samenvatting voor de admin.** Per klant oud en nieuw totaal, het aantal verstuurde berichten, en wie geen
  bericht kreeg (gast, geen wijziging, mislukt), zoals de samenvatting bij het publiceren met BIN.
- **N8. Volgorde bij B.** Eerst `/move_boxes` en afronden, daarna beide aanbiedingen in `/process_delivery` als
  volledig geleverd. Anders krijgen klanten ook `wholesale_units_cancelled` of `wholesale_units_delayed` voor
  dezelfde tekorten. Dit staat in de helptekst van `/move_boxes`.

## Gebruik

```
/split_offer 12          voorbeeld: klanten, bestellingen, dozen → [Bevestigen] [Annuleren]
/move_boxes 12 2         voorbeeld: de laatste 2 bestelde dozen en wie erin zit → [Bevestigen] [Annuleren]
```

Na bevestigen het splitsscherm:

```
✂️ Splitsing [12] ↔ [57] (nog niet afgerond)
[12] Duo A+B · €10,00 · 4 dozen · 31 klanten
[57] Duo A+B · €0,00 · 4 dozen · 31 klanten   (A)
[✏️ Naam 12] [✏️ Prijs 12] [✏️ Beschrijving 12]
[✏️ Naam 57] [✏️ Prijs 57] [✏️ Beschrijving 57]
[✅ Afronden en klanten informeren] [✅ Afronden zonder bericht]
[↩️ Splitsing annuleren]
```

Het scherm geeft per klant (ingekort tot een aantal regels) oud en nieuw totaal weer, zodat de admin vóór het
afronden ziet wat de klanten te zien krijgen. Opnieuw `/split_offer 12` (of `57`) op een aanbieding met
`split_pending` opent hetzelfde scherm weer; `/move_boxes` ook.

Toegang: beide commando's `admin_command` in `COMMAND_ROUTES`; alle knoppen admin-only (geen `customer=True`);
prompts alleen in de privéchat van de admin. Knopdata blijft onder 64 bytes (`offer_id`'s, geen box-id's).

## Commit-stappen

Elke stap is één commit met groene tests (`pytest`, coverage niet onder `fail_under`).

- [x] **OS-1 `feat: split fields on offers`.** `split_kind`, `split_partner`, `split_role`, `split_pending`,
  `split_box_ids` op `Offer`; lezen en schrijven in `OfferRepository` (ontbreekt in oude items: `None`/`False`/`[]`).
  Tests: rondreis door de repository, oude items zonder de velden.
- [x] **OS-2 `feat: per-customer totals before and after a split`.** Pure functie in `services/offer_split.py`: uit de
  betrokken bestellingen van twee aanbiedingen en hun (nieuwe) naam en prijs per klant oud totaal, nieuw totaal en de
  regels voor het bericht, plus "verandert er iets" (N1, N2). Tests: A, B verplaatst, B niet verplaatst, geannuleerde
  bestellingen, ongewijzigde klant, niet-betrokken dozen van een eerdere ronde.
- [x] **OS-3 `feat: copy an offer with its ordered boxes and orders in one transaction`.**
  `OfferRepository.create_split_copy` (D6, D7, D11): `attribute_not_exists` op nieuwe items; het origineel krijgt de
  splitsvelden onder voorwaarde dat `split_pending` uit staat en de status gelijk is aan wat gelezen is; elke
  gekopieerde bestelling en doos onder voorwaarde dat ze nog `ordered` is. Facade-methode in `database.py`. Tests
  (moto): alles of niets, >100 geweigerd, geen `ORDER_CREATED`, geleverde rondes niet gekopieerd.
- [x] **OS-4 `feat: move the last ordered boxes of an offer to a copy in one transaction`.**
  `OfferRepository.move_boxes_to_copy` (D8, D11): dozen en bestellingen met voorwaarde op `offer_id`, status en
  `box_id`. Tests (moto): laatste `n` op `created_at`, alles of niets, >100 geweigerd.
- [x] **OS-5 `feat: undo a pending split`.** `cancel_split` voor beide soorten (D12), één transactie. Tests (moto):
  A en B terug naar de toestand van vóór fase 1 (op naam, prijs en beschrijving na), geweigerd als er iets geleverd is.
- [x] **OS-6 `feat: reprice the orders of a split and close it`.** `finish_split` (D10): prijzen in delen via
  `price_item`, `split_pending` als laatste uit, geweigerd bij `awaiting_payment` of later. Tests (moto): herhalen na
  een halve afronding, weigering, niet-betrokken dozen ongemoeid.
- [x] **OS-7 `feat: copy offer images for a split copy`.** S3-objecten kopiëren naar het prefix van de kopie en
  `images` van de kopie daarnaar laten wijzen (D9). Tests (moto S3): wissen op het origineel laat de kopie intact.
- [x] **OS-8 `feat: /split_offer`.** Regel in `COMMAND_ROUTES` (`admin_command`), voorbeeld, bevestigen en annuleren
  van het voorbeeld; callback-routes (admin-only, passende `keyboard=`); voorwaarden D5 met eigen foutmeldingen;
  vertalingen in `nl.json` en `en.json`. Rijen in `tests/test_command_dispatch.py` en
  `tests/test_callback_dispatch.py`. Na bevestigen voorlopig een eenvoudige bevestiging; het splitsscherm komt in OS-10.
- [x] **OS-9 `feat: /move_boxes`.** Idem voor B, met `<offer_id> <aantal>` en de controle uit D5.
- [x] **OS-10 `feat: split screen to edit both offers`.** Het splitsscherm met de zes bewerkknoppen en het
  klantvoorbeeld; prompt types `split_name`, `split_price`, `split_description` in `ANSWER_ROUTES` (D14, geen sync);
  terug naar het scherm na elk antwoord; opnieuw openen via het commando op een aanbieding met `split_pending`. Tests:
  dispatch, validatie, geen `sync_offer_messages`, prompt na afronden doet niets.
- [x] **OS-11 `feat: finish or cancel a split and tell the customers`.** Knoppen "Afronden en klanten informeren",
  "Afronden zonder bericht" en "Splitsing annuleren"; berichten volgens N1–N5; samenvatting N7. Tests: één bericht
  per klant, gasten overgeslagen, geen bericht zonder wijziging, mislukt bericht stopt het afronden niet, taal per
  klant, dubbel tikken op afronden stuurt geen tweede bericht.
- [x] **OS-12 `feat: no payment request for orders of a pending split`.** Het betaalverzoek slaat bestellingen van
  aanbiedingen met `split_pending` over en zegt dat (D13). Tests.
- [x] **OS-13 `docs: split_offer and move_boxes`.** Helptekst (met N8), `telegram-commands.json`, README, changelog.
  `setup-commands.sh` niet uitvoeren: dat doet de eigenaar bij het deployen.

## Beslissingen tijdens de bouw

(De bouwer vult dit aan: elke keuze die dit document niet vastlegt, met de reden.)

- **B1 (OS-2). De oude naam als parameter.** N2 noemt de oude naam in het klantbericht, maar fase 2 overschrijft
  de naam van beide aanbiedingen en de bestellingen bewaren geen naam. `customer_changes` krijgt de oude naam daarom
  als parameter; fase 1 bewaart hem op het origineel (B3). Het oude totaal komt wel uit de bestellingen (D2).
- **B2 (OS-2). Oud aantal.** Bij A heeft iedere klant hetzelfde aantal in beide aanbiedingen: het oude aantal is
  wat de klant in het origineel bestelde (niet de som, dat zou dubbel tellen). Bij B is het de som van beide.
- **B3 (OS-3). Nieuw veld `split_old_name`.** Fase 1 schrijft de naam van het origineel in `split_old_name`, in
  dezelfde transactie, onder voorwaarde dat de naam nog is zoals gelezen. Zonder dit veld is de oude naam voor het
  klantbericht (N2) na fase 2 weg.
- **B4 (OS-3). Transactiegrootte bij A is 2 + 2 × (dozen + bestellingen).** OS-3 vraagt een voorwaarde op elke
  gekopieerde doos en bestelling ("nog `ordered`"). Een `Put` van de kopie kan geen voorwaarde op het origineel
  hebben, dus elke voorwaarde is een eigen `ConditionCheck`, en die telt mee in de 100 items. D11 rekende met
  2 + dozen + bestellingen. Liever weigeren dan zonder controle kopiëren: de grens ligt daardoor bij 49 dozen plus
  bestellingen samen. Het voorbeeld weigert al vóór het bevestigen (zelfde berekening, `copy_transaction_size`).
  Het `offer_id` van de kopie wordt pas na die controle uitgegeven.
- **B5 (OS-4). Voorwaarde op de hoeveelheid van een verplaatste doos.** Naast `offer_id` en status moet een
  verplaatste doos nog evenveel bevatten als gelezen. Anders kan een bestelling die intussen (via `/edit_order`) in
  die doos is gezet, achterblijven bij het origineel terwijl haar doos naar de kopie gaat.
- **B6 (OS-5). Annuleren controleert dozen van het origineel, niet zijn bestellingen.** Bij annuleren worden de
  dozen en bestellingen van de kopie met voorwaarden geschreven; van het origineel wordt niets geschreven. Voor
  "nog `ordered`" aan de kant van het origineel volstaat een `ConditionCheck` op de status van zijn betrokken dozen:
  leveren zet de doos en haar bestellingen samen op een andere status. Zo blijft annuleren binnen de omvang van
  fase 1. Vooraf weigert `cancel_split_as_read` als een betrokken bestelling (niet geannuleerd) of doos niet meer
  `ordered` is (`NOT_ORDERED`). Een bestelling die tijdens fase 2 geannuleerd is, gaat bij B gewoon mee terug.
- **B7 (OS-5). Herkomst van een eerdere splitsing.** Wordt een aanbieding gesplitst die zelf de kopie van een
  afgeronde splitsing is, dan overschrijft fase 1 haar `split_kind`, `split_partner` en `split_role`; annuleren maakt
  ze leeg. De oude herkomst is dan weg. Dat is alleen informatie, geen geld of doosinhoud.
- **B8 (OS-5, bouw in OS-8). Geen nieuwe bestellingen tijdens een splitsing.** `allocate` vult ook bestelde dozen
  met ruimte, dus een aanbieding met `split_pending` (origineel of, bij status `active`, de kopie) kan tijdens fase 2
  nog bestellingen krijgen, die dan maar half in de splitsing zitten. Daarom weigert `execute_order` (klant,
  `/order_for`, BIN) een aanbieding met `split_pending` met de gewone melding "uitverkocht". Een bestelling die net
  vóór fase 1 binnenkomt, laat fase 1 weigeren (voorwaarde op de doosinhoud).
- **B9 (OS-6). Afronden begint met een claim: `split_finishing`.** D10 laat afronden in delen toe en na een fout
  herhalen. Maar na een halve afronding hebben sommige bestellingen al hun nieuwe prijs, en dan klopt het "was"-bedrag
  (D2: de som van de huidige prijzen) niet meer. Daarom zet afronden eerst voorwaardelijk `split_finishing` op het
  origineel (alleen als de splitsing loopt en niemand anders afrondt). Alleen de aanroep die de claim zette
  (`FinishResult.first`) berekent vooraf de klantoverzichten en mag berichten sturen (OS-11); een herhaling rondt
  af zonder klantberichten en zegt dat tegen de admin. Dat dekt ook dubbel tikken op "Afronden". Zodra de claim staat,
  kan de splitsing niet meer geannuleerd worden (`FINISHING`; de voorwaarde staat ook in de transactie van
  annuleren): met deels nieuwe prijzen zou annuleren verkeerde bedragen achterlaten. Het afsluiten wist
  `split_finishing` en `split_old_name`.
- **B10 (OS-6). Welke statussen een nieuwe prijs krijgen.** Toegestaan: `pending`, `ordered`,
  `received_partial_delayed`, `ready_for_labeling`, `labeling_completed`. Weigeren: `awaiting_payment` en
  `completed`. Het tegoed (`credit_applied`) blijft zoals het is, met een voorwaarde dat het niet veranderd is.
- **B11 (OS-8). B8 gebouwd, met een kleine rest.** `_place_request` leest de aanbieding opnieuw vóór elke poging
  en plaatst niets als `split_pending` aan staat (de klant krijgt de gewone melding "uitverkocht"). Er blijft een
  venster van milliseconden: een bestelling die de aanbieding net vóór fase 1 las en net ná fase 1 schrijft. Dat
  sluiten vraagt een voorwaarde op de aanbieding in de bestaande ordertransactie; die raakt elke bestelling en valt
  buiten deze functie. Een splitsing begint vrijwel altijd op een uitverkochte aanbieding zonder ruimte.
- **B12 (OS-8). Menu-regels al bij het commando.** `tests/test_command_menu.py` eist dat elk admin-commando in het
  admin-menu van `telegram-commands.json` staat. De regel voor `/split_offer` (en in OS-9 `/move_boxes`) komt
  daarom in de stap van het commando; OS-13 doet de rest van de documentatie.
- **B13 (OS-8). Een eigen handler, `offer_split`.** Alle commando's en knoppen van de splitsing zitten in
  `handlers/admin/offer_split_commands.py` (sleutel `offer_split`), niet in de grote `OfferCommands`. De bestaande
  handlers voor naam, prijs en beschrijving blijven ongemoeid.
- **B14 (OS-10). De prijs van de kopie op het scherm.** Het voorbeeldscherm onder "Gebruik" laat bij A €0,00 voor de
  kopie zien, maar D6 zegt dat de kopie eerst de prijs van het origineel heeft. Ik volg D6: het scherm geeft de prijs
  van de aanbieding weer (de bestellingen van de kopie kosten tot het afronden €0, D2). De klantregels maken het
  gevolg zichtbaar: zolang de admin niets aanpast, ziet elke klant bij A het dubbele bedrag ("€20,00 → €40,00").
- **B15 (OS-10). Bewerken op het splitsscherm is voorwaardelijk.** Naam, prijs en beschrijving worden geschreven in
  een transactie met de voorwaarde dat de splitsing loopt en niet wordt afgerond (`split_finishing`). Zo kan een
  prijs niet veranderen nadat het afronden de bestellingen al herprijsde. Een prompt tijdens het afronden zegt dat.
- **B16 (OS-10). Prijsinvoer.** "6,50", "6.5" en "€ 6" worden geaccepteerd; groter dan 0, kleiner dan 10000, hoogstens
  twee decimalen. Een lege naam wordt geweigerd; een lege beschrijving mag. Na een ongeldig antwoord volgt het scherm
  opnieuw (de prompt is dan gesloten; de admin tikt opnieuw op ✏️).
- **B17 (OS-10). `/move_boxes <id>` zonder aantal** opent het scherm als de aanbieding `split_pending` heeft; zonder
  lopende splitsing blijft het aantal verplicht.
- **B18 (OS-11). Afronden en annuleren zonder extra bevestiging.** Het scherm heeft de drie knoppen uit N4 en D12
  direct; het klantvoorbeeld op hetzelfde scherm is de bevestiging. Na een tik verdwijnen de knoppen van dat bericht.
- **B19 (OS-11). Annuleren stuurt klanten geen bericht.** Klanten hoorden niets over de splitsing zolang die niet
  afgerond was, dus bij annuleren ook niet. Het annuleerbericht aan de admin zegt dat aanpassingen aan naam, prijs en
  beschrijving blijven (D12).
- **B20 (OS-11). Wat er in het bericht staat.** "Je bestelling van <oude naam> (<oud aantal> stuks, €<oud totaal>) is
  aangepast: <reden>", dan per aanbieding naam, aantal × stukprijs = bedrag, en "Nieuw totaal: €… (was €…)". De
  klantoverzichten worden berekend vóór het afronden schrijft (D2). Een klant die niet gevonden wordt, telt in de
  samenvatting bij "gast (of onbekende klant)". Een herhaalde afronding (B9) stuurt niemand een bericht en zegt dat
  tegen de admin.
- **B21 (OS-12). Alleen bij de start van het betaalverzoek gefilterd.** `start_send_overviews` leest elke betrokken
  aanbieding vers (niet de gecachte lijst) en laat de bestellingen van aanbiedingen met `split_pending` weg, ook als
  vertraagde regel. Bij het invoeren van de betaallink wordt niet opnieuw gefilterd: een splitsing die daartussen
  begint, bevat alleen bestellingen met status `ordered` (D5), dus geen bestelling uit dit overzicht.
- **B22 (OS-13). Een nieuw changelog-item.** De pagina "Up to 2026-12-01" paste met de nieuwe regels niet meer in
  één Telegram-bericht (`tests/test_changelog.py`). De regels staan daarom in een nieuw bovenste item,
  "From 2026-12-01". De README heeft een eigen sectie "Splitting an Offer".
