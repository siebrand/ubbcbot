# Leveretiketten uit de picklijst: beslisregels

`scripts/picklist_labels.py` maakt van een picklijst (de CSV van de orderexport) een PDF met leveretiketten van
50x25 mm, één pagina per etiket, in de volgorde waarin ze gedrukt en geplakt worden. Dit document beschrijft de regels
die de volgorde, de groepering en de tekst op de etiketten bepalen. Alle logica zit in het script; de bot verandert
er niet door. Wie een regel in het script verandert, past dit document mee aan.

```bash
test_env/bin/python scripts/picklist_labels.py ~/Downloads/orders_prod_active_….csv --print bluetooth
```

Het script draait in `test_env`. Wat het nodig heeft (reportlab voor de PDF, bleak voor Bluetooth) staat in
`tests/requirements.txt`: Dependabot houdt het bij en `scripts/sync-venv.sh` installeert het.

De PDF komt naast de picklijst (`…_etiketten.pdf`), niet in de repository: hij bevat klantnamen. `--print bluetooth`
drukt af via Bluetooth, `--print` via USB (`Munbyn_Printer_0`); `--sample` maakt een proefdruk met van elke opmaak
het eerste etiket (hoogstens 10). De commando's en wat Bluetooth nodig heeft, staan in
[scripts/README.md](../scripts/README.md). `--list-names` geeft per aanbieding de naam op de etiketten weer.

## Invoer

- De picklijst heeft de kolommen `Naam`, `Voornaam`, `Product`, `Prijs`, `Locatie`, `Verpakking`, met één regel per
  besteld stuk. `Prijs` en `Locatie` worden niet gebruikt.
- **Fles of blik** volgt de kolom `Verpakking` (`fles`/`bottle`, `blik`/`can`). Uitzondering: staat er `blik` maar
  heeft de naam 75cl of 37,5cl, dan is het een fles. Dat is dezelfde regel die de bot hanteert bij het aanmaken en
  hernoemen. Een aanbieding uit de tijd vóór de verpakking werd opgeslagen, staat namelijk als blik in de lijst.
  Zonder kolom of waarde beslist dezelfde naamregel. Het script meldt elk van deze gevallen.
- **Inhoud van één stuk** komt uit de naam: `44cl` is 1 × 44cl, `2x44cl` is 2 × 44cl, `6x37,5cl` is 6 × 37,5cl en
  `35,5cl / 47,3cl` is 1 × 35,5cl plus 1 × 47,3cl. `??cl` of een naam zonder maat telt als één stuk van onbekende
  maat (`?cl`); het script meldt dat.
- Het script meldt ook: regels zonder product (er komt geen etiket voor), regels zonder naam (samengevoegd onder
  `?`) en één `Naam` met verschillende voornamen (als één klant behandeld).

## Volgorde

1. **Eerst alle flessen**, dan alle blikken.
2. **Flessen per aanbieding** (alfabetisch op productnaam), en binnen een aanbieding per klant. Zo plak je een
   aanbieding in één keer af.
3. **Blikken per maat** (oplopend; onbekende maat als laatste), en binnen een maat per klant. Zo pick je één maat
   tegelijk en staan er minder dozen op tafel.

## Etiketten scheuren

- Een etiket kan in **2 of 3 delen** naast elkaar worden verdeeld (25 of 16,7 mm breed), met een verticale
  stippellijn ertussen. Het etiket gaat in de breedte door de printer, dus zo is de scheurlijn kort (25 mm).
- Op een etiket met 2 of 3 delen staat de tekst een kwart gedraaid: de regels lopen langs de hoogte van het etiket
  (23 mm). Draai een deel een kwartslag naar links om het te lezen. Zo zijn de regels in een deel van 3 langer dan de
  breedte (14,7 mm), en leest elk gescheurd deel op dezelfde manier.
- Een deel heeft hoogstens 8 regels; een deel van 3 (gedraaid, 16,7 mm hoog) hoogstens 5. Tekst die niet op één regel
  past, loopt door op de volgende; een woord dat langer is dan de regel, wordt afgebroken.

## Flessen

- Elke fles krijgt een eigen deel met de klantnaam, de aanbieding en een teller (`2/5`: fles 2 van de 5 die deze
  klant van deze aanbieding heeft besteld).
- De delen gaan in de volgorde hierboven naast elkaar op de etiketten: een deel komt naast het vorige als alle delen
  van dat etiket dan nog passen (hoogstens 3). Eén etiket kan dus flessen van verschillende klanten en aanbiedingen
  hebben; de klantnaam en de aanbieding staan op elk deel.
- De maat van de fles speelt bij de verdeling geen rol: ook een fles van 75cl krijgt een deel, geen heel etiket.

## Blikken: houders en dozen

- Per klant en per maat worden alle blikken opgeteld, over alle aanbiedingen heen.
- Ze gaan in **dozen van 12**, **houders van 4** en **houders van 2**; een houder is altijd vol. Een blik dat
  overblijft, krijgt een eigen etiket (**los blik**):
  1. Zoveel mogelijk volle dozen van 12.
  2. Een rest van 10 of 11 gaat in een doos (anders zijn er drie of vier houders en losse blikken nodig: 4 + 4 + 2 of
     4 + 4 + 2 + 1). Een rest van 9 blijft 4 + 4 + 1.
  3. Een kleinere rest gaat in houders van 4. Wat daarna overblijft (0 tot 3), gaat in een houder van 2 en een los
     blik: 3 = 2 + 1, 2 = 2, 1 = 1.
  
  Voorbeelden: 1 = los blik, 3 = 2 + los blik, 6 = 4 + 2, 7 = 4 + 2 + los blik, 9 = 4 + 4 + los blik, 14 = 12 + 2,
  23 = 12 + 12 (met 11).
- De blikken worden in de grootste houder eerst gelegd, de aanbieding met de meeste blikken eerst, zodat een
  aanbieding in zo weinig mogelijk houders terechtkomt.
- **Eén deel per doos, houder of los blik**: de klantnaam met een teller (`1/3`: houder 1 van de 3 van deze klant
  in deze maat; die komen achter elkaar uit de printer), het soort houder met de inhoud (`Houder 4: 4 × 44cl`,
  `Los blik: 1 × 44cl`) en per aanbieding het aantal (`2× Verdant Putty`).
- De delen komen in de volgorde hierboven naast elkaar op de etiketten: een deel komt naast het vorige als alle delen
  van dat etiket dan nog passen (hoogstens 3). Eén etiket kan dus houders van verschillende klanten hebben; de
  klantnaam staat op elk deel.
- Past een doos niet in één kolom op een heel etiket (meer dan 8 regels), dan krijgt de doos een heel etiket met de
  aanbiedingen in **twee kolommen** onder de klantnaam en de doos. Zo'n etiket wordt niet gescheurd. Past het ook zo
  niet, dan gaan de overige aanbiedingen verder in een volgend deel met "(vervolg)" achter de doos.

## Namen op de etiketten

### Klanten

Nooit de volledige naam. De kolom `Naam` is de voornaam gevolgd door de achternaam; de bot zet een tussenvoegsel
achter de achternaam ("Bergen van") en soms een bijnaam tussen haakjes. De kolom `Voornaam` heeft de voornaam apart.
Het script neemt die als voornaam, ook als hij uit meer woorden bestaat (`Henk Jan`). Ontbreekt de kolom (een
picklijst van vóór die kolom), dan geldt het eerste woord als voornaam. Verder leest het de tussenvoegsels (van, de,
der, enzovoort) waar ze ook staan, laat het de bijnaam weg, en is de rest de achternaam.

- Iedere klant begint met de korte vorm van de bot: **voornaam en de eerste letter van de achternaam** (`Bram B`,
  `Henk Jan E`).
- Hebben twee klanten in de picklijst dezelfde korte naam, dan krijgen eerst de klanten met een tussenvoegsel dat
  erbij, als beginletters (`Bram v B`, `Jan vd V`). De ander houdt de korte naam (`Bram B`).
- Is het dan nog niet uniek, dan krijgen de klanten die de naam delen er telkens een letter van de achternaam bij
  (`Anna Smi` en `Anna Sme`), tot de namen verschillen.
- Twee klanten met precies dezelfde volledige naam zijn in de picklijst niet te onderscheiden: de lijst voegt ze al
  samen tot één klant.

### Aanbiedingen

De naam van een aanbieding op het etiket is **nooit dubbelzinnig**: hij past bij geen enkele andere aanbieding uit
dezelfde picklijst.

- De stijlaanduiding tussen haakjes (alleen hoofdletters: `(WILD)`, `(PALE / IPA)`, `((BA)OATMEALSTOUT)`) en de maat
  (`2x44cl`) vallen weg. Haakjes met kleine letters blijven (`(season 16|17)`, `(Blend No. 3)`).
- De etiketnaam bestaat uit de eerste woorden (minstens twee) en eventueel `…` met de laatste woorden:
  `Azvex Lolling`, `Funky Fluid … Cuvee #1`, `3 Fonteinen … No. 6`.
- Hij is eenduidig als geen andere aanbieding met dezelfde eerste woorden begint en (bij `…`) op dezelfde laatste
  woorden eindigt.
- Van alle eenduidige namen wint de kortste, met deze voorwaarden:
  - Een ingekorte naam heeft minstens 12 tekens (`Azvex Leaf Sheep`, niet `Azvex Leaf`).
  - Het eerste deel eindigt niet op een vulwoord (x, the, de, van, …) of op een woord zonder twee letters of cijfers
    (`Zichovec x Moersleutel`, niet `Zichovec x`).
  - Geen deel begint of eindigt midden tussen haakjes.
  - Het deel na `…` heeft een woord van minstens twee letters (`Cuvee #1`, niet `#1`).
  - `…` telt voor 6 extra tekens: alleen de eerste woorden winnen, tenzij `…` echt korter is.
- Is de hele naam ook het begin van een andere naam, dan komt de maat erachter (`Track Beamer 44cl`). Is dat nog niet
  genoeg (twee aanbiedingen die alleen in stijlaanduiding verschillen), dan komt de stijlaanduiding er ook bij, en
  anders een nummer (`#2`). Zo hebben nooit twee aanbiedingen dezelfde naam; het script meldt elk van deze gevallen.

## Opmaak

- Pagina 50 x 25 mm, rondom 1 mm marge (ook binnen elk deel), Arial Narrow Bold (Helvetica Bold als die er niet is).
- Alle tekst is **7 pt vet**: de kleinste maat die op het geprinte etiket nog goed leesbaar is. De tekst wordt nooit
  groter of kleiner; zo passen er vaker 2 of 3 delen op een etiket. Op een etiket passen 8 regels.
- De tekst staat bovenaan in elk deel (bij gedraaide tekst: bovenaan na het draaien); de teller staat aan het eind
  van de regel van de klantnaam.
- Heeft een deel toch meer dan 8 regels (alleen bij een extreem lange naam op een heel etiket), dan eindigt de
  achtste regel op `…`; in een doos met twee kolommen vallen de regels die niet passen weg. Het script meldt elk
  deel dat zo is ingekort, zodat je dat etiket nakijkt.
- Tekens die het lettertype niet heeft (zoals een emoji in een naam) vallen weg, en het script meldt welke; een letter
  met een accent die ontbreekt, wordt de letter zonder accent.
- Afdrukken via Bluetooth tekent de etiketten met Arial Narrow Bold, hetzelfde lettertype waarmee de opmaak is
  berekend. Ontbreekt dat, dan stopt het script vóór het afdrukken in plaats van met een ander lettertype te tekenen.
- **Het UBBC-logo** (`scripts/assets/ubbc-logo.png`) komt in elk deel waar ruimte is: rechtsonder, in het grootste
  vierkant dat 0,5 mm van de tekst blijft. Is dat vierkant kleiner dan 8 mm, dan komt er geen logo (kleiner is het
  op het etiket niet herkenbaar). Een heel etiket met weinig tekst krijgt dus een groot logo; een deel met veel
  regels geen. In een gedraaid deel staat het logo mee gedraaid, net als de tekst.
