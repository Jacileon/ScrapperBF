# Prompts Google Stitch — VEILLE BF

> Colle d'abord le **bloc GLOBAL** (il fixe l'ADN visuel), puis génère **un écran à la fois**
> en collant le bloc global résumé + le prompt de l'écran voulu. Garde les libellés en français.

---

## 0) BLOC GLOBAL (ADN visuel — à rappeler sur chaque écran)

```
PRODUCT: "Veille BF" — premium SaaS web app that helps Burkina Faso businesses find, track and 
win public tenders (marchés publics / appels d'offres). Users are non-technical entrepreneurs 
and SMEs. Language: French. Platform: responsive web app with a fixed left sidebar + top bar.

VISUAL DNA
- Premium, clean, convivial, African-modern. Lots of white space, soft depth, rounded corners 
  (14–20px cards, 8–10px inputs/buttons). Subtle shadows, light borders (#E7ECEA).
- Colors: primary deep emerald/teal green (#0E8C6B / #0B7A5E), amber/gold accent (#F4B430), 
  blue accent (#2563EB) for volumes, red (#DC2626) for urgency. Background near-white #F8FAF9, 
  surfaces #FFFFFF, ink #0F172A, muted #64748B. Clean dark mode variant.
- Typography: rounded humanist sans (Inter / Plus Jakarta Sans). Big friendly headings, 
  comfortable line-height. No technical jargon — plain warm French.
- Components: stat tiles (icon in soft-tint square + big number + label), market cards, 
  sector chips (colored pill with icon), deadline pills (green = ouvert, amber = ferme bientôt, 
  grey = clôturé, emerald = résultat), filter bar (search box + dropdowns), chip-row toggles.

LAYOUT
- Fixed LEFT SIDEBAR with logo "VEILLE BF" and nav: Accueil, Marchés publics, Mes marchés, 
  Résultats, Entreprises, Radar concurrent, Intelligence, Autorités, Bulletins officiels, 
  Recherche, Mon espace. Active item highlighted with soft green tint + left accent bar.
- TOP BAR: page breadcrumb, a search icon, a notification bell 🔔 with badge, user avatar.
- Content max-width ~1100px, generous padding.

MOTION & ANIMATION (make it feel alive and addictive)
- Section reveals: soft fade + slide-up on scroll (staggered for card grids).
- Cards lift on hover (translateY -2px + soft shadow + green border).
- Animated number counters on all stat tiles.
- Animated progress/score bars that fill on load.
- Skeleton shimmer while loading; smooth page transitions.
- Success micro-animations (check / subtle confetti) on actions like "Suivre" or "Ajouter".
- Floating soft gradient blobs behind hero headings.

Keep it SIMPLE and scannable, but premium, dynamic and delightful.
```

---

## 1) ACCUEIL (dashboard.html)

```
Screen: "Accueil" — the home dashboard. Follow the VISUAL DNA above.

HERO (welcome block)
- Small eyebrow pill with a sparkles icon: "Veille des marchés publics · Burkina Faso".
- Big headline: "Trouvez les marchés publics faits pour votre entreprise".
- Subtitle: "Chaque appel d'offres et demande de prix du Burkina Faso, déjà trié par secteur 
  et prêt à lire. Repérez les bonnes opportunités en quelques secondes."
- Two buttons: primary "Voir les marchés" (briefcase icon), ghost "Explorer par secteur".
- A small live freshness line with a green pulsing dot: "À jour le 27/11/2026 · 15 420 marchés suivis".
- Soft animated gradient blobs behind the heading.

STAT BAND (3 animated stat tiles, counters)
1. briefcase icon (green) — "15 420" — "Marchés disponibles"
2. grid icon (amber) — "13" — "Secteurs d'activité"
3. coins icon (blue) — "847 Mds FCFA" — "Volume cumulé suivi"

SECTION "À saisir rapidement" (clock icon, link "Toutes les échéances →")
- 3 market cards of tenders closing soonest, each with an amber/red deadline pill "J-3".

SECTION "Explorez par secteur" (grid icon)
- Subtitle: "Choisissez votre domaine d'activité pour aller droit aux marchés qui vous concernent."
- A grid of ~13 colorful SECTOR TILES, each: colored icon, sector name (BTP & Construction, 
  Fournitures & Équipements, Informatique & Télécoms, Santé, Transport, Agriculture, 
  Services, Études & Conseil, Énergie…), and a count badge (e.g. "1 240").

SECTION "Derniers marchés publiés" (newspaper icon, link "Voir tout →")
- A grid of 6 MARKET CARDS. Each card: sector chip + type pill (Appel d'offres / Demande de prix) 
  on top, bold tender title (2 lines), authority line with a landmark icon, bottom row with a 
  deadline pill and the budget amount in FCFA.

Footer line: "Données publiques issues des bulletins officiels de la DGCMEF (Burkina Faso)."
```

---

## 2) MARCHÉS PUBLICS (markets.html)

```
Screen: "Marchés publics" — the full tender list. Follow the VISUAL DNA.

HEADER: eyebrow "Toutes les opportunités", title "Marchés publics", 
subtitle "Parcourez les appels d'offres et demandes de prix publiés au Burkina Faso."

FILTER BAR (one row, wraps on mobile)
- Large search box with magnifier icon: "Rechercher un objet, une autorité, une référence…".
- Dropdown "Tous les secteurs".
- Dropdown "Tous les types" (Appel d'offres / Demande de prix / Manifestation d'intérêt).
- Dropdown sort: "Échéance la plus proche / Plus récents / Montant le plus élevé".

CHIP ROW labelled "Échéance": toggle chips — "Toutes" (active), "Ferme bientôt" (clock icon), 
"Ce mois-ci", "Encore ouvertes", "Clôturées". Active chip = solid green.

RESULTS BAR: left count in bold "1 284 marchés"; right side a "60 par page" dropdown and a 
small "CSV" download button.

MARKET CARD GRID (responsive, 2–3 columns, staggered reveal). Each card:
- top: sector chip (colored) + type pill + optional "J-5" deadline pill (amber if soon).
- bold title (2 lines, e.g. "Travaux de construction d'un bâtiment administratif").
- authority row: landmark icon + "Ministère de la Santé".
- bottom row: deadline pill (green "Ouvert" / grey "Clôturé") + budget "45 000 000 FCFA".
- hover: lift + green border.
"Afficher plus de marchés" button centered below the grid.
```

---

## 3) MES MARCHÉS (suivis.html) — cockpit de pilotage

> Cet écran a DEUX niveaux : une **vue LISTE** (tous les marchés suivis + aide au pilotage) et,
> au clic sur un marché, une **vue DÉTAIL à onglets** (Détails · Préparer ma soumission ·
> Partenaires · Résultat & délibération). Génère les deux vues.

### 3A — VUE LISTE (pilotage de mes marchés suivis)

```
Screen: "Mes marchés suivis" — a personal pilot/cockpit for tracked tenders. Follow the VISUAL DNA.

HEADER: eyebrow "Votre veille personnelle", title "Mes marchés suivis", 
subtitle "Pilotez les marchés qui comptent : préparez vos soumissions, trouvez des partenaires, 
et recevez les résultats dès leur publication — sans rien manquer."

PILOT STAT BAND (4 animated counter tiles, clickable as filters):
1. clock (green) — "7" — "En cours"
2. flame/alarm (amber→red) — "2" — "Ferme bientôt (J-7)"
3. pen/edit (blue) — "3" — "Je soumissionne"
4. trophy (emerald) — "4" — "Résultats publiés"

HELP / GUIDANCE STRIP (dismissible soft card, lightbulb icon): 
"Comment bien gérer vos marchés suivis" — 3 short tips in a row with small icons:
 • "Cochez ‘Je soumissionne’ pour suivre votre préparation." 
 • "Ouvrez un marché → onglet Préparer ma soumission pour votre checklist." 
 • "Les résultats arrivent ici automatiquement dès la délibération 🔔."

A small toolbar: a segmented filter (Tous / En cours / Je soumissionne / Clôturés / Résultats) 
+ a sort dropdown (Échéance la plus proche / Récemment suivis).

LIST split into 3 GROUPS, each with a header (icon + title + count):
1. "Résultats publiés" (trophy)  2. "En cours" (clock)  3. "Clôturés" (archive).

Each FOLLOWED-MARKET CARD (clickable → opens the DETAIL view), horizontal row:
- Left (main): bold tender title, meta line (landmark icon + authority, sector chip, budget, 
  "Dépôt : 12/12/2026"). 
  • A slim PROGRESS line "Préparation : 3/8 pièces prêtes" with a tiny green progress bar 
    (only when the user marked "Je soumissionne").
  • A checkbox label "Je compte soumissionner".
  • When a result exists: a highlighted green inner box "Attributaire : [ENTREPRISE] · 
    38 000 000 FCFA · 5 offres" + a short debrief line (écart au budget).
- Right (side): a STATUS PILL at top — amber/red "J-2" (clock) / green "Ouvert" / grey "Clôturé" 
  (lock) / emerald "Résultat publié" (trophy) — a bell toggle "Alertes activées 🔔", 
  and a small "×" remove button (red on hover).
- Hover: card lifts + green border. A chevron hints it opens the detail.

EMPTY STATE: centered soft card, bookmark icon, "Aucun marché suivi pour l'instant", helper text, 
button "Explorer les marchés".
Success micro-animation (check) when a market is removed or marked "je soumissionne".
```

### 3B — VUE DÉTAIL D'UN MARCHÉ SUIVI (au clic)

```
Screen: detail view of ONE followed tender. Follow the VISUAL DNA. Opens from the list (slide-in).

TOP: breadcrumb "Mes marchés › [objet du marché]". A header panel: status pill + deadline 
COUNTDOWN ("J-2 · clôture le 12/12/2026 à 09:00 TU") with a subtle animated ring, bold tender 
title, authority (landmark), sector chip, budget. Action buttons: "Suivre/Suivi ✓", bell toggle 
"Alertes 🔔", "Télécharger le dossier (DAO)".

A TAB BAR (4 tabs, animated underline): 
"Détails" · "Préparer ma soumission" · "Partenaires" · "Résultat & délibération".

TAB 1 — DÉTAILS DU MARCHÉ
- Info grid cards: Type (Appel d'offres), Référence, Autorité contractante, Secteur, 
  Budget estimé, Date & heure limite, Nombre de lots, Caution demandée, Lieu de retrait du dossier.
- A "Lots" list if several (lot number + intitulé + montant estimé).
- A "Pièces exigées" preview + button "Voir l'avis d'origine (DAO)".

TAB 2 — PRÉPARER MA SOUMISSION
- A big CHECKLIST with a header progress ring "3/8 pièces prêtes · 37%" + deadline reminder.
- Grouped, checkable items (each: checkbox, label, optional "Joindre un fichier" + note):
  • Dossier administratif: RCCM, IFU, Attestation de situation fiscale, Attestation CNSS, 
    Attestation de non-faillite, Pouvoir du signataire.
  • Dossier technique: références de marchés similaires, moyens humains, moyens matériels, 
    planning d'exécution.
  • Offre financière: bordereau des prix, devis quantitatif, caution de soumission.
- A smart note: "Checklist adaptée au type de marché (Appel d'offres · Travaux)."
- A side box "Rappels" with toggles ("Me rappeler à J-3", "à J-1") and a notes field 
  "Mes remarques sur ce dossier".
- Micro-animations: items check off with a satisfying tick; progress ring fills.

TAB 3 — PARTENAIRES
- Intro: "Montez un groupement ou trouvez un sous-traitant pour renforcer votre offre."
- SUGGESTED PARTNERS grid (cards from the Entreprises directory): avatar + name + sector chip + 
  city + mini KPIs (marchés gagnés, taux de réussite) + contact (tél/email) + a button 
  "Proposer un groupement" and "Contacter". Suggestions ranked by complementary sector + 
  track record on this authority/sector.
- A second list "Concurrents probables sur ce marché" (from history/radar): companies that 
  usually bid on this authority/sector — name + "a gagné X marchés similaires" — so the user 
  sizes up the competition.
- A small CTA linking to the full Entreprises directory.

TAB 4 — RÉSULTAT & DÉLIBÉRATION (auto-updated)
- A STATUS TIMELINE (horizontal, animated): Suivi → Clôturé → Résultat publié → Délibéré. 
  The current step glows green, future steps are muted.
- BEFORE result: a waiting state — big bell icon, "En attente du résultat", 
  "Vous serez prévenu automatiquement dès la publication et la délibération 🔔", 
  with the alert channels shown (cloche, email, WhatsApp) as small toggles.
- AFTER result: the green WINNER BOX (trophy badge + "Attributaire" + company + awarded amount + 
  "5 offres reçues") + a debrief line (écart au budget estimé, votre position si vous avez 
  soumissionné). If infructueux: grey box with the reason.
- Then the full DELIBERATION TABLE: columns Rang / Soumissionnaire / Montant offre TTC / Statut 
  (winner row highlighted green "Retenu"; others "Non retenu" + motif). Lot tabs if multiple lots.
- Button "Voir la fiche de l'attributaire" and "Voir l'avis d'origine".

AUTOMATIC RESULTS SYSTEM (describe the visible mechanism across the app):
- Each followed market auto-listens for its published result; when the DGCMEF bulletin with the 
  deliberation is detected, the market moves to "Résultat publié", a 🔔 notification badge appears 
  in the top bar, and this tab fills in automatically — no manual refresh.
- Show a notification toast example: "Résultat publié : [objet] — Attributaire [ENTREPRISE]".
```

---

## 4) RÉSULTATS (resultats.html)

```
Screen: "Résultats des marchés" — tender awards & deliberations. Follow the VISUAL DNA.

HEADER: eyebrow "Attributions & délibérations", title "Résultats des marchés", 
subtitle "Qui a remporté quel marché, pour quel montant. Résultats provisoires et procès-verbaux 
de délibération au Burkina Faso."

STAT BAND (3 animated tiles):
1. trophy (green) — "4 210" — "Marchés attribués"
2. coins (blue) — "612 Mds FCFA" — "Montant total attribué"
3. building icon (amber) — "2 830" — "Entreprises retenues"

FILTER BAR: search "Rechercher un objet, un attributaire, une autorité…" + "Tous les secteurs" 
dropdown + sort (Plus récents / Montant attribué le plus élevé / Plus de concurrents).
CHIP ROW labelled "Statut": "Tous" (active), "Attribués" (trophy), "Infructueux".

RESULT CARD GRID. Each card:
- top: sector chip + a pill "Attribué" (green trophy) OR "Infructueux" (grey) + optional "Lot 2".
- bold tender title + authority (landmark icon).
- a highlighted WINNER BOX: green tinted, trophy badge in a square + "Attributaire" label + 
  company name; on the right the awarded amount in FCFA. (Infructueux variant = grey box with 
  a reason line.)
- bottom row: date pill "12/11/2026 · 6 plis" + amount.
- actions row: a green "Voir la délibération" button (eye icon) + "Avis d'origine →" link.

MODAL (when clicking "Voir la délibération"): a centered dialog with blurred backdrop, pop-in 
animation. Header with sector chip + status + tender title + authority. Body: the green winner 
box (attributaire + montant), an info grid (Bulletin officiel, Date de parution, Date 
dépouillement, Concurrents/Plis, Référence, Délai d'exécution), then a TABLE 
"Délibérations & offres des concurrents" with columns Rang / Soumissionnaire / Montant offre TTC / 
Statut (winner row highlighted green with a "Retenu" badge). If several lots, lot tabs above the table.
```

---

## 5) ENTREPRISES (entreprises.html)

```
Screen: "Entreprises" — directory of companies that win/bid on tenders. Follow the VISUAL DNA.

HEADER: eyebrow "Attributaires & soumissionnaires", title "Entreprises", 
subtitle "Les entreprises qui remportent les marchés publics : performances, montants et coordonnées."

STAT BAND (3 tiles): building (green) "9 540 Entreprises recensées"; coins (blue) 
"612 Mds FCFA Montant total remporté"; trophy (amber) "[Top company name] — Top attributaire".

FILTER BAR (wraps): search "Nom, IFU, RCCM, téléphone, email, ville…" + dropdowns 
"Tous les secteurs", "Toutes les villes", "Tous les contacts" (Avec téléphone / Avec email direct / 
Avec IFU / Avec adresse / Coordonnées complètes), and sort (Plus de marchés gagnés / Montant total 
remporté / Plus actives / Meilleur taux de réussite).
CHIP ROW "Afficher": Toutes, Attributaires (trophy), Avec téléphone, Avec email, Avec IFU, 
Tél + Email (sparkles), Groupements (users).

COMPANY CARD GRID. Each card:
- head: rounded square avatar with 2 initials (green tint) + company name (2 lines).
- meta: sector chip + optional "Groupement" chip + city badge (map-pin) + "Email" badge.
- a 3-cell KPI row: "12 gagnés" (green), "34 soumis.", "35% réussite".
- a contact strip: phone, email (clickable), IFU — each with an icon.
- bottom: a green pill "coins · 120 000 000 FCFA" + "Fiche →".

COMPANY DETAIL VIEW (when a card is opened): breadcrumb "Entreprises › Fiche"; a header panel 
with big avatar + company name + sector/city chips; a 4-tile stat band (Marchés gagnés, 
Total remporté, Soumissions, Taux de réussite with a gauge icon); then two columns — left a table 
"Marchés remportés" (Objet / Date / Montant / Avis), right a "Coordonnées" panel (téléphone, IFU, 
RCCM, email, adresse, ville, each with copy buttons); below a table "Historique des soumissions 
& observations".
```

---

## 5b) ENTREPRISE — Fiche détaillée (vue au clic sur une entreprise)

```
Screen: detailed company profile ("Fiche entreprise"), opened when clicking a company card.
Follow the VISUAL DNA. Language: French. Premium, animated, scannable.

BREADCRUMB: "Entreprises › Fiche" (chevron). A ghost "Retour" button.

HEADER PANEL (card):
- Large rounded-square avatar (58px) with the company's 2 initials, green tint.
- Company name as a big heading (e.g. "Consortium Faso BTP & Hydraulique SARL").
- A row of chips under the name: sector chip(s) (colored), an optional "Groupement" chip 
  (users icon) if it's a joint venture, and a city badge (map-pin, e.g. "Ouagadougou").
- Soft animated gradient blob behind the header.

STAT BAND — 4 animated counter tiles (icon in soft-tint square + big number + label):
1. trophy (green) — "12" — "Marchés gagnés"
2. coins (blue) — "612 000 000 FCFA" — "Total remporté"   (if unknown: "Répertoire / N.C.")
3. file-text (amber) — "28" — "Soumissions"
4. gauge (green) — "43%" — "Taux de réussite"  (show a small animated progress ring)

TWO-COLUMN LAYOUT (left wider ~1fr, right ~300px; stacks on mobile):

LEFT — "Marchés remportés" (panel, trophy icon):
- A clean, light data table (not spreadsheet-heavy). Columns: Objet (bold title + a muted 
  sub-line with authority · Lot n · Réf.), Date, Montant (right-aligned, FCFA; "Répertoire / N.C." 
  when missing), and an "Avis" button linking to the source tender (market page).
- Rows reveal with a soft stagger; hover highlights the row.
- Empty state: "Aucun marché remporté recensé."

RIGHT — "Coordonnées" (panel, phone icon):
- A vertical list of contact rows, each: a soft-tint icon square + label (uppercase, muted) + 
  value, and a copy button (copies to clipboard, shows a toast). Rows: 
  Téléphone (click-to-call), IFU, RCCM, Email (click-to-mail), Adresse / BP, Ville.
- Hide any row with no data. If nothing: "Coordonnées non renseignées dans les avis."
- A small muted footnote: "X offres jugées conformes sur Y soumissions."

BELOW (full width) — "Historique des soumissions & observations" (panel, file-text icon, with a 
count): a table — columns Marché & observations (bold objet + muted authority · Lot + an italic 
"observations/motifs" line when present), Statut (green "Retenu" / muted "Non retenu" + a 
conformité sub-line), Montant offre (right-aligned FCFA). Winner rows tinted green.

MOTION: counters count up, the réussite ring fills on load, tables stagger-reveal, cards lift on 
hover, copy buttons give a check + toast. Keep it premium but calm and readable.
```

---

## 6) RADAR CONCURRENT (radar.html) — *garder l'esprit du rendu que tu aimes*

```
Screen: "Radar concurrent" — competitor watch. Follow the VISUAL DNA. Make this the most 
visually striking screen — keep the animated radar visualization.

HEADER: eyebrow "Surveillance de la concurrence", title "Radar concurrent", 
subtitle "Ajoutez les entreprises qui vous font face. Dès qu'une d'elles remporte un marché, 
vous recevez une alerte dans votre cloche 🔔."

HERO RADAR VISUAL (centerpiece):
- A circular animated RADAR with concentric rings, a rotating sweep beam, and glowing blips 
  (each blip = a watched competitor) placed at different radii. Soft green glow, subtle grid.
- When a competitor "wins", its blip pulses brighter with a ripple ring animation.
- Tasteful, premium, not noisy — emerald/teal with gold highlights.

ADD BAR: an input "Nom exact d'une entreprise…" + a green button "Surveiller" (plus icon).

WATCHED COMPETITOR LIST (cards): each row — rounded square avatar with initials, company name, 
meta line "8 marchés gagnés · 21 soumissions", a sub-line "Dernier gain : [objet du marché] · 
04/11/2026", and a small "×" remove button (red on hover).

EMPTY STATE: centered card with a radar icon, "Aucun concurrent surveillé", helper text 
"Ajoutez une entreprise ci-dessus. Astuce : copiez un nom d'attributaire depuis la page Entreprises."

Add a "ping" success animation when a competitor is added to the radar.
```

---

## 7) INTELLIGENCE MARCHÉ (intelligence.html)

```
Screen: "Intelligence marché" — analytics & predictions. Follow the VISUAL DNA.

HEADER: eyebrow "Données qui donnent l'avantage", title "Intelligence marché", 
subtitle "Tendances en temps réel, marchés récurrents attendus, fiabilité des autorités et 
prix réellement attribués — tiré de l'historique officiel."

TOP STAT BAND (3–4 animated tiles with trend arrows).

TWO-COLUMN PANELS:
- Left panel "Secteurs les plus actifs" (trending-up icon): a list of horizontal animated BAR 
  ROWS — sector label + a green filling bar + a count on the right.
- Right panel "Autorités les plus actives" (landmark icon): same animated bar-row style.

FULL-WIDTH PANEL "Veille prédictive — marchés récurrents attendus" (sparkles icon): 
subtitle "Des autorités qui repassent régulièrement les mêmes types de marchés : anticipez avant 
publication." A list of prediction items: bold authority + expected market type, a muted detail 
line, and a confidence badge ("Confiance haute" green / "moyenne" amber).

TWO PANELS at bottom:
- "Fiabilité d'une autorité" (shield icon): a lookup input "Nom d'une autorité…" + "Analyser" 
  button, and a results area with a big score number + key/value rows (taux d'infructueux, 
  concentration des attributions, principaux gagnants).
- A price-benchmark panel: a big index number + key/value rows of prices actually awarded.

Animate bars filling and numbers counting up on load.
```

---

## 8) AUTORITÉS (authorities.html)

```
Screen: "Autorités contractantes" — the public buyers. Follow the VISUAL DNA.

LIST VIEW: header + a filter/search bar; a grid of AUTHORITY CARDS, each with a rounded square 
avatar (initials, green tint), the authority name, badges (region, type), and a small KPI row 
(marchés publiés, montant total, taux d'infructueux).

DETAIL VIEW: an "auth-hero" panel — large avatar, authority title, a row of badge pills 
(région, nombre de marchés, fiabilité), and quick stats on the right. Below: a stat band, a 
table of recent tenders from this authority, and a panel showing top awarded companies. 
Keep it clean, premium, scannable.
```

---

## 9) BULLETINS OFFICIELS (directory.html)

```
Screen: "Bulletins officiels & Calendrier" — daily bulletins of the DGCMEF. Follow the VISUAL DNA.

A CALENDAR TOOLBAR (surface card): month navigation (prev/next arrows + month dropdown), and 
view toggle buttons (Calendrier / Liste). A monthly CALENDAR GRID where days that have an 
official bulletin show a green dot/badge and the count of markets published that day; clicking a 
day reveals that bulletin. Below (or as list view): a list of bulletin entries — date, bulletin 
number (e.g. "Quotidien N° 4218"), number of markets, and a "Consulter" link. 
Soft hover states, premium and tidy.
```

---

## 10) RECHERCHE (search.html)

```
Screen: "Recherche" — advanced search. Follow the VISUAL DNA.

PAGE TITLE "Recherche" + subtitle "Trouvez en quelques secondes les marchés qui vous intéressent." 
+ a ghost "Réinitialiser" button (rotate icon).

TWO-COLUMN LAYOUT:
- LEFT sidebar panel "Filtres de recherche" (filter icon): fields — Mot-clé (input), 
  Type de document (Avis d'appel d'offres / Demande de prix / Résultat provisoire), 
  Statut (Ouvert / Résultat), Région (input), Secteur (input). Clean labeled form fields.
- RIGHT: a result toolbar with "Résultats de recherche" + a count badge + a sort dropdown 
  (Pertinence / Date / Montant); below a single-column list of MARKET CARDS (same card style 
  as Marchés publics).

Live filtering feel: results fade/slide in as filters change.
```

---

### Conseils d'usage Stitch
- Génère **écran par écran** (Stitch gère mal 10 écrans d'un coup).
- Pour pousser une anim précise : ajoute une phrase courte, ex. *« make the radar sweep rotate 
  continuously and blips pulse with a ripple »*.
- Réutilise la **même sidebar + top bar** sur chaque écran (copie le bloc LAYOUT) pour la cohérence.
- Le code Stitch (HTML/Tailwind) s'adaptera ensuite à ton front existant dans `web/app/`.
