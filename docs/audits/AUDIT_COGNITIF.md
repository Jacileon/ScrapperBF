# Analyse cognitive du référentiel entreprises — pourquoi c'est faux, et quoi en faire

> Lecture **réelle** des lignes (pas de script de décision). J'ai ouvert les cas que tu cites
> et leur **contexte source** (le marché, le lot, les montants, la colonne d'origine) pour
> comprendre, comme le ferait un humain, ce que l'extracteur n'a pas compris.

---

## 1. La cause racine (ce que l'extracteur ne « comprend » pas)

L'extracteur lit les tableaux des PV **colonne par colonne, par position**, sans comprendre
le **sens** de chaque case. Or la mise en page des PV change d'un marché à l'autre. Résultat :
quand l'ordre des colonnes diffère, il attrape la **mauvaise colonne** comme « nom
d'entreprise ».

**Preuve lue en base** — le « nom » `425 110` :
- `nom_soumissionnaire = "425 110"`
- `observations = "19 000 220  5 221 630 \n 06 BALI SA-SERVICES HT"`

Donc la vraie ligne du PV était :
`N° 06 | Montant lu 19 000 220 | Montant corrigé 5 221 630 | Écart 425 110 | BALI SA-SERVICES`
→ l'extracteur a pris la colonne **Écart** (`425 110`) comme nom, et a poussé le **vrai nom
(BALI SA-SERVICES)** dans les observations.

**Un humain comprend instantanément** : « 425 110 est un montant, BALI est l'entreprise ».
L'extracteur, non — il n'a pas la sémantique. C'est exactement ce que tu voulais éviter en
demandant une extraction « cognitive ».

Ce décalage ne se produit **que dans les tableaux financiers** (analyse des prix des demandes
de prix / appels d'offres). Dans les **listes simples** (constitution de base de données), il
n'y a pas de colonnes de montants, donc l'extraction est propre (ex. le lot 1437 : 63
entreprises, toutes bien extraites : NABANIA DISTRIBUTION, ECODEV International, Défi 2000…).

---

## 2. Les trois populations réelles (ce qu'il y a vraiment en base)

**A. Vrais noms propres** — la majorité. À garder tels quels.

**B. Variantes d'une même entité** — le même nom écrit de plusieurs façons.
La **clé de vérité, c'est l'IFU** (identifiant fiscal unique), pas la ressemblance de texte.
Exemple lu :
| nom_canonique | IFU |
|---|---|
| `STB`, `S T B`, `STB SARL`, `SOCIETE DE TRANSIT & BUREAUTIQUE (STB)` | **00028029W** (le même) |
→ ce sont **toutes la même entreprise**. Le bon nom canonique = la forme complète
`SOCIÉTÉ DE TRANSIT & BUREAUTIQUE (STB)`, et l'abréviation est **entre parenthèses** dans le
nom complet. C'est là que se lit l'association — pas dans la ressemblance des lettres.

**C. Artefacts (ne sont PAS des entreprises)** — des montants, écarts, dates, références RCCM,
numéros de ligne tombés dans la colonne « nom ». Ex. `425 110`, `2 414 377`, `763 000`,
`726 664`. Ce sont des **chiffres déjà présents ailleurs** (colonnes montant) → ils ne valent
rien comme « entreprise ». Le vrai nom est souvent récupérable dans les **observations**.

---

## 3. Ce que le script a fait de travers (tes exemples)

- **BUCO** : le script a collé `ABUCOM`, `LIBUCOD`, `SBUCO`, `BUCOTRAP`, `BUCOM` ensemble
  **parce qu'ils partagent les lettres « BUCO »**. Mais ce sont des entreprises **différentes**
  (IFU différents : ABUCOM=00031696H, LIBUCOD=00193659Z, SBUCO=00090006Y). ❌
  **La bonne lecture** : seuls `SBUCO`, `SBUCO BTP`, `SBUCO-BTP` et
  `SOCIÉTÉ BURKINABÈ DE CONSTRUCTION (SBUCO)` vont ensemble (IFU 00090006Y).

- **STB** : `STB`, `S T B`, `STB SARL`, forme complète → **tous ensemble** (IFU 00028029W).
  Mais `STB International`, `STB Visio` = **autres entreprises** (activité/nom différents, pas
  le même IFU) → à laisser séparés. Un `STB` nu sans IFU reste **ambigu** → ne pas forcer.

- **TELIA** : `CABINET TELIA CONSULTING` = `TELIA CONSULTING` (IFU 00117988C) → ensemble.
  `TELIA INFORMATIQUE` et `TELIA MULTI SERVICES` = **activités différentes, pas d'IFU commun**
  → entités distinctes, **ne pas fusionner**.

- **ECODEV** : `ECODEV` a l'IFU **00148387L** (bien établie). `ECODEV INTERNATIONAL` n'a **pas
  d'IFU** et n'apparaît qu'une fois → **impossible de prouver que c'est la même** → laisser séparé.

**Leçon** : la ressemblance de texte **ne prouve rien**. Seuls **l'IFU** et la **lecture du nom
complet (abréviation entre parenthèses)** prouvent l'identité.

---

## 4. Verdict — qu'est-ce qui vaut la peine d'être gardé ?

| Population | Garder ? | Comment |
|---|---|---|
| Vrais noms propres | ✅ Oui | tels quels |
| Variantes d'une même entité | ✅ Oui, **fusionnées** | ancrées sur **l'IFU** ; canonique = forme complète `… (ABRÉV)` |
| Artefacts numériques (montants/écarts) | ❌ **Non** | ce sont des montants déjà en base ; **récupérer le vrai nom dans `observations`**, sinon jeter |
| Codes RCCM / dates / n° de ligne comme nom | ❌ Non | jeter (ou re-parser) |

Attention au faux ami : **`Défi 2000` EST une vraie entreprise** (mot « Défi » + millésime),
à ne pas confondre avec `2 414 377` qui est un pur montant. Un humain fait la différence ;
une regex « contient des chiffres » non.

---

## 5. La vraie correction (cognitive, pas regex)

1. **Ancrer sur l'IFU** : regrouper par IFU, et pour chaque IFU prendre comme nom canonique la
   **forme complète** (`SOCIÉTÉ … (XXX)`). Fiable, démontré (STB, SBUCO). *(La fusion par IFU
   déjà faite prenait le nom le plus fréquent ; on peut la raffiner pour préférer la forme
   complète.)*
2. **Ne jamais fusionner sur la ressemblance de texte** sans IFU (sinon BUCO). Les cas sans IFU
   → revue humaine (tes CSV), pas d'automatisme.
3. **Re-parser les lignes financières** : là où le « nom » est un montant, **relire les
   observations** pour récupérer le vrai nom (ex. `425 110` → `BALI SA-SERVICES`).
4. **Le vrai remède en amont** : refaire l'extraction avec une **étape sémantique (LLM)** qui
   *comprend* le tableau — « cette colonne = montant, celle-ci = entreprise » — au lieu
   d'extraire par position de colonne. C'est précisément l'extraction « cognitive » que tu
   demandais au départ. Une passe LLM qui, pour chaque lot, reçoit le texte brut du PV et rend
   `{entreprise, montant_lu, montant_corrigé, conformité, rang}` proprement résoudrait les 3
   problèmes d'un coup (variantes, artefacts, colonnes décalées).

---

*Analyse faite par lecture directe des enregistrements (STB, BUCO, TELIA, ECODEV, lots financiers
et lot 1437), sans script de décision automatique.*
