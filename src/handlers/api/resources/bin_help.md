# BIN: automatisch bestellen

_Laatst bijgewerkt: 2026-12-01_

Met BIN ("buy it now") leg je vast welke bieren je altijd wilt hebben. Zodra er een
aanbieding verschijnt die past, bestelt de bot die direct voor je, nog voordat de
aanbieding in de groep komt. Je hoeft dus niet op te letten en bent altijd op tijd.

## Goed om te weten

- **Een match is een aankoop.** Past een aanbieding bij een van je regels, dan wordt
  er besteld. Een BIN-bestelling is definitief: je kunt die niet zelf annuleren.
- **Je krijgt bericht.** De bot stuurt je een bericht met wat er voor je is besteld,
  welke regel dat deed en wat het kost.
- **Alleen nieuwe aanbiedingen.** BIN werkt op het moment dat een aanbieding wordt
  gepubliceerd. Aanbiedingen die al lopen, bestel je zoals altijd.
- **Hoogstens 3.** Een regel koopt hoogstens 3 eenheden van een aanbieding. Hoeveel
  BIN in totaal koopt, is niet begrensd: er komen zo nodig dozen bij. Wie de oudste
  regel heeft, wordt als eerste besteld.
- **Goedgekeurd zijn.** BIN bestelt alleen voor goedgekeurde leden.
- **De beheerder kijkt mee.** Voordat een aanbieding wordt gepubliceerd, ziet de
  beheerder wie er via BIN zou kopen. De beheerder kan BIN voor een aanbieding
  overslaan, voor één persoon of voor iedereen. Word je overgeslagen, dan krijg je
  daarover een bericht met een bestelknop, zodat je de aanbieding zelf kunt bestellen.
- **De groep** ziet alleen je bestelling, zoals bij elke andere bestelling. Je regels
  zelf zijn alleen zichtbaar voor jou en de beheerder.

## Hoe een aanbieding heet

BIN kijkt alleen naar de naam van een aanbieding. Die is opgebouwd als:

`Brouwerij Biernaam (STIJL / ANDERE STIJL) inhoud`

Bijvoorbeeld: `Kromme Haring Vlaggenschip (NEIPA) 33cl` of
`Põhjala Cellar Series Öö ((BA)STOUT / IMPERIAL STOUT) 1x50cl 2x33cl`.

- **Brouwerij en biernaam**: de woorden vóór de haakjes.
- **Stijlen**: wat tussen de haakjes staat, gescheiden door `/`. Meerdere stijlen
  betekent minstens twee bieren in de aanbieding. Een stijl als `(BA)STOUT` is er
  ook twee: een `BASTOUT` en een `STOUT`.
- **Inhoud**: wat er achter de haakjes staat, zoals `75cl`, `2x33cl` of
  `1x50cl 2x33cl`. Eén eenheid van de aanbieding is die hele inhoud.

Hoofdletters en accenten maken niet uit: `pohjala` vindt ook `Põhjala`.

## Een regel toevoegen

Stuur de bot:

`/bin_add [aantal] woorden … [style:stijl,…] [not:woord,…] [price:maximum]`

| Onderdeel | Betekenis |
|---|---|
| `2x` | Het aantal eenheden, alleen als eerste woord. Zonder aantal is het 1. Maximaal 3. |
| woorden | Woorden die allemaal in de naam van brouwerij en bier moeten staan, als heel woord, in willekeurige volgorde. |
| `33cl`, `2x33cl` | Een inhoud. `33cl` past bij elke aanbieding met een flesje of blik van 33cl; `2x33cl` alleen bij precies twee van 33cl. |
| `style:ipa` | Een stijl die precies moet kloppen. Meerdere stijlen met komma's: `style:tipa,qipa` betekent TIPA óf QIPA. Heeft een aanbieding meerdere stijlen, dan moeten ze allemaal in je regel staan. |
| `not:bipa` | Wat er niet in mag zitten: een woord uit de naam, een stijl of een inhoud. Meerdere met komma's. |
| `price:12.50` | De hoogste prijs per eenheid die je wilt betalen. |
| `*` | Joker aan het begin of eind: `smoothie*` (begint met), `*ipa` (eindigt op), `*stout*` (bevat). |

Een stijl telt alleen met `style:`. Bij `/bin_add folkingebrew ipa` zoekt de bot
"ipa" in de naam van het bier, niet in de stijl. Bedoel je de stijl, schrijf dan
`/bin_add folkingebrew style:ipa`. Denkt de bot dat je een stijl bedoelde, dan zegt
hij dat.

Een stijl moet precies kloppen: `style:ipa` past bij IPA, maar niet bij DIPA, NEIPA
of BIPA. Wil je alle soorten IPA, gebruik dan de joker: `style:*ipa`.

Heeft een aanbieding meerdere stijlen, dan moet elke stijl in je regel staan. Een
pakket `(IPA / DIPA / TIPA)` is dus geen TIPA: `style:tipa,qipa` bestelt het niet,
`style:ipa,dipa,tipa` en `style:*ipa` wel. Zo ook `(BA)STOUT`: dat bestel je met
`style:stout,bastout` of `style:*stout`, niet met alleen `style:stout`.

Na `style:` en `not:` scheiden komma's de onderdelen. Schrijf een inhoud daar dus met
een punt: `not:0.75l`, niet `not:0,75l`. Een stijl met een spatie erin, zoals
IMPERIAL STOUT, schrijf je met de joker: `style:*stout*`.

## Voorbeelden

| Je stuurt | Je krijgt |
|---|---|
| `/bin_add tommie sjef` | Alles van Tommie Sjef, 1 per aanbieding. |
| `/bin_add 2x folkingebrew style:ipa` | Elke IPA van Folkingebrew, 2 per aanbieding. |
| `/bin_add 2x folkingebrew style:*ipa not:bipa` | Elke soort IPA van Folkingebrew behalve BIPA, 2 per aanbieding. |
| `/bin_add kromme haring 33cl` | Kromme Haring in 33cl. |
| `/bin_add kromme haring not:75cl` | Kromme Haring, maar geen 75cl. |
| `/bin_add style:tipa,qipa` | Elke TIPA of QIPA, van welke brouwerij ook, maar geen pakket met ook andere stijlen. |
| `/bin_add alvinne price:12.50` | Alvinne tot € 12,50 per eenheid. |
| `/bin_add pulfer smoothie*` | Pulfer smoothie of smoothies. |
| `/bin_add style:*stout* not:*pastry*` | Elke stout, maar geen pastry stout. |

Na het toevoegen geeft de bot je regel weer zoals hij die begrepen heeft, met de
recente aanbiedingen die erbij gepast zouden hebben. Zo zie je meteen of je regel
doet wat je bedoelt.

## Meerdere regels

Je mag zoveel regels hebben als je wilt. Passen er meerdere regels van jou bij
dezelfde aanbieding, dan krijg je één bestelling met het hoogste aantal van die
regels, niet de som.

## Je regels bekijken en verwijderen

Stuur `/bin`. Je krijgt al je regels, met het aantal en eventueel een notitie van de
beheerder. Onder elke regel staat een 🗑-knop om hem te verwijderen. Een verwijderde
regel bestelt niets meer; wat al besteld is, blijft besteld.

Ook de beheerder kan op jouw verzoek een regel voor je aanmaken. Die staat in je
lijst met "toegevoegd door de beheerder", en je kunt hem zelf verwijderen.

## Privacy

Je regels worden bewaard tot jij of de beheerder ze verwijdert, of tot je account
wordt verwijderd. Ze zitten in je gegevensexport (`/my_data`). Meer hierover staat in
de privacyverklaring (`/privacy`).

## Vragen

Werkt een regel niet zoals je verwacht, of wil je hulp bij het opstellen? Vraag het
de beheerder.
