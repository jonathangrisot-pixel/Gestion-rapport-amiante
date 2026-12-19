# Reprise d'historique amiante (DTA · RAT · RAD)

Application web pour reprendre l'historique complet des diagnostics amiante d'un bâtiment :
import de tous les PDF (toutes années), lecture en plusieurs passes sans oubli, traçabilité de
chaque matériau, doublons tranchés explicitement, croquis + listing des pièces, et export
**sur votre propre modèle** (.xlsx / .docx) ou copier-coller direct dans Word.

> Règle d'or : **rien n'est inventé.** Toute information absente des PDF est affichée
> « À vérifier / Non précisé » et l'incertitude est journalisée (page + extrait + motif).

---

## Architecture

```
GitHub (monorepo)
├── apps/web      → Vercel : Next.js 16 (App Router) + React 19 + TypeScript + Tailwind 4
│                   + fonction Python api/pipeline_tick.py et paquet worker/ (PyMuPDF, Claude optionnel)
├── apps/worker   → Optionnel : image Docker du même worker en continu (avec OCR Tesseract)
└── supabase      → Postgres (schéma, RLS, fonctions de file), Auth, Storage (pdfs, croquis, exports)
```

**Traitement par lots, sans rien installer.** Les fonctions Vercel sont limitées en durée : la
lecture d'un PDF de plusieurs centaines de pages n'est donc jamais faite d'un bloc. Le navigateur
envoie le PDF directement dans Supabase Storage, une fonction SQL crée le traitement
(job → passes → lots de pages), puis, **tant que l'application est ouverte**, le composant
`PipelineDriver` appelle la fonction Python Vercel `/api/pipeline_tick`. Chaque appel vérifie la
session de l'utilisateur, exécute des lots pendant ~150 s au plus (limite 300 s) et rend la main ;
le navigateur relance tant qu'il reste du travail. Si l'onglet est fermé, le traitement reprend
à la prochaine ouverture, là où il s'était arrêté (baux SQL).

Sur Vercel, l'OCR Tesseract n'est pas disponible : les pages scannées sont signalées
« À vérifier » (ou lues par Claude si `ANTHROPIC_API_KEY` est renseignée). Pour l'OCR, ou un
traitement qui continue onglet fermé, lancez en plus le worker Docker (section 4) : il partage la
même file, sans risque de double traitement.

### Pipeline par PDF

| Passe | Contenu | Découpage |
|---|---|---|
| 0 Préparation | ouverture, nombre de pages, type de rapport / n° de dossier / date **seulement s'ils sont écrits** (page + extrait conservés) | 1 tâche |
| 1 Extraction | texte natif, OCR Tesseract si page scannée, transcription vision (Claude) des pages tableau/labo illisibles, repérage pages labo / croquis | lots de N pages |
| 2 Recensement | chaque matériau : positifs, négatifs, hors analyse (jugement personnel / document technique), à vérifier ; pièces ; contrôle anti-hallucination de chaque valeur contre le texte | lots de N pages (+ page suivante en contexte pour les tableaux coupés) |
| 3 Audit croisé | tableaux coupés, numéros tronqués, prélèvements labo non recensés, analyses introuvables, champs manquants, chronologie DTA/RAT/RAD, contradictions entre rapports, **candidats doublons**, extraction des croquis | 1 tâche par PDF |

Reprise sur erreur : chaque lot a 3 tentatives (backoff 15 s, 30 s, 60 s…). Un worker qui
plante libère ses lots automatiquement (bail expiré). Si des lots restent en échec, le
traitement passe « Lots en échec » avec les boutons **Relancer les pages en échec** et
**Continuer sans ces pages** (chaque lot manquant devient une anomalie critique).

### Arborescence complète

```
.
├── .env.example
├── .gitignore
├── package.json                      # workspaces npm (apps/web)
├── README.md
├── supabase/
│   ├── config.toml
│   └── migrations/
│       ├── 20261219000001_schema.sql            # types, tables, index, triggers
│       ├── 20261219000002_rls.sql               # Row Level Security
│       ├── 20261219000003_storage.sql           # buckets pdfs / croquis / exports + policies
│       ├── 20261219000004_pipeline.sql          # file de traitement multi-passes
│       ├── 20261219000005_review_exports.sql    # doublons, suppression doc, liens PDF
│       └── 20261219000006_metadata_propagation.sql
├── apps/web/
│   ├── package.json  tsconfig.json  next.config.ts  postcss.config.mjs  proxy.ts
│   ├── app/
│   │   ├── globals.css  layout.tsx  page.tsx  not-found.tsx
│   │   ├── login/ (page.tsx, LoginForm.tsx, actions.ts)
│   │   ├── auth/signout/route.ts
│   │   ├── modeles/page.tsx
│   │   ├── batiments/[id]/ (layout.tsx, page.tsx, materiaux/, doublons/, anomalies/, croquis/, export/)
│   │   └── api/
│   │       ├── buildings/[id]/route.ts          # DELETE : suppression définitive (BDD + Storage)
│   │       ├── buildings/[id]/export/route.ts   # POST : export .xlsx / .docx sur modèle
│   │       ├── buildings/[id]/croquis/route.ts  # GET : croquis & pièces .xlsx / .docx / .zip
│   │       └── documents/[id]/route.ts          # DELETE : suppression d'un PDF
│   ├── components/  (AppHeader, BuildingsManager, DeleteBuildingDialog, BuildingTabs, DocumentsPanel,
│   │                 JobProgress, MaterialsTable, DuplicatesQueue, AnomaliesLog, SketchesTab,
│   │                 ExportPanel, TemplatesManager)
│   └── lib/  (env, auth, http, labels, types, pipeline, storage, building,
│              supabase/{client,server,admin,proxy}, export/{fields,anchors,html,data,xlsx,docx})
├── apps/web/api/pipeline_tick.py               # fonction Vercel Python : exécute des lots du pipeline
├── apps/web/requirements.txt  vercel.json      # dépendances Python et durée max (300 s)
├── apps/web/worker/                            # paquet Python partagé (Vercel + Docker)
│   ├── main.py  config.py  db.py  context.py  errors.py  llm.py  pdf_utils.py  pdf_links.py  text_utils.py
│   └── handlers/ (__init__.py, prepare.py, extract.py, inventory.py, heuristics.py, audit.py)
└── apps/worker/  Dockerfile  requirements.txt  .env.example   # worker continu optionnel
```

---

## 1. Supabase

1. Créez un projet sur <https://supabase.com> (région UE conseillée).
2. **Schéma** — au choix :
   - CLI : `npm i -g supabase` puis
     ```bash
     supabase login
     supabase link --project-ref VOTRE_REF
     supabase db push          # applique supabase/migrations/*.sql dans l'ordre
     ```
   - ou SQL Editor du tableau de bord : exécutez les 6 fichiers de `supabase/migrations/` **dans l'ordre**.
3. **Storage** : les buckets privés `pdfs`, `croquis`, `exports` sont créés par la migration 3.
   Limite de taille : le plan Free accepte 50 Mo par fichier ; pour des PDF plus lourds,
   passez en Pro puis réglez *Storage › Settings › Upload file size limit* (la migration autorise 200 Mo).
4. **Auth (mode utilisateur unique protégé)** :
   - *Authentication › Sign In / Providers* : désactivez **Allow new users to sign up**.
   - *Authentication › Users › Add user* : créez votre compte (e-mail + mot de passe, « Auto confirm »).
   - *Authentication › URL Configuration* : *Site URL* = l'URL Vercel (ex. `https://amiante.vercel.app`).
   - Mettez aussi votre e-mail dans `ALLOWED_EMAILS` (double verrou côté application).
5. **Clés** (*Project Settings › API Keys*) : URL du projet, clé `anon`/publishable, clé `service_role`/secret.

## 2. Variables d'environnement

| Variable | Où | Rôle |
|---|---|---|
| `NEXT_PUBLIC_SUPABASE_URL` | Vercel + local | URL du projet |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Vercel + local | clé publique (soumise aux RLS) |
| `SUPABASE_SERVICE_ROLE_KEY` | Vercel (serveur) + worker | suppression Storage en cascade, worker. **Jamais** préfixée `NEXT_PUBLIC_` |
| `ALLOWED_EMAILS` | Vercel + local | e-mails autorisés, séparés par des virgules |
| `NEXT_PUBLIC_PIPELINE_BATCH_SIZE` | Vercel + local | pages par lot (défaut 10) |
| `SUPABASE_URL` | worker | URL du projet |
| `WORKER_ID`, `WORKER_POLL_SECONDS`, `WORKER_LEASE_SECONDS` | worker | identification, attente, durée de bail |
| `OCR_ENABLED`, `OCR_LANGUAGE`, `OCR_MIN_NATIVE_CHARS` | worker | OCR Tesseract des pages scannées |
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `CLAUDE_EFFORT` | worker (optionnel) | lecture vision + recensement assisté (`claude-opus-5-5` par défaut) |

## Lecture gratuite des pages scannées (OCR)

Les pages scannées (bulletins d'analyse, tableaux photocopiés) sont lues **dans le navigateur** avec
Tesseract.js, sans service payant : le PDF est téléchargé depuis le bucket privé et lu sur le poste,
aucune page n'est envoyée à un tiers (seuls le moteur OCR et le dictionnaire français sont téléchargés
depuis cdn.jsdelivr.net). Le texte est rangé dans la table `page_ocr`, puis l'analyse du document est
relancée automatiquement pour l'intégrer, sauf si des lignes ont été corrigées à la main entre-temps
(un bandeau invite alors à cliquer sur « Relancer l'analyse complète »). Les valeurs tirées d'une page
OCR sont marquées « à vérifier » et les références non retrouvées ne déclenchent qu'une alerte simple.

## Confidentialité des PDF

Les rapports peuvent contenir des informations sensibles. L'application est privée par construction :

- **Accès** : connexion obligatoire, inscriptions publiques désactivées dans Supabase, et liste blanche `ALLOWED_EMAILS` vérifiée à chaque requête (`proxy.ts`).
- **Fichiers** : les buckets `pdfs`, `croquis` et `exports` sont privés. Les fichiers ne sont servis que par des liens signés de courte durée (10 min pour les PDF et exports), générés pour un utilisateur connecté.
- **Données** : RLS sur toutes les tables ; chaque utilisateur ne voit que ses bâtiments.
- **Clés** : la clé secrète (`service_role` / `sb_secret_…`) n'est jamais exposée au navigateur ; elle ne vit que dans les variables serveur Vercel et le `.env` du worker.
- **Analyse par Claude (optionnelle)** : si `ANTHROPIC_API_KEY` est renseignée dans le worker, le texte et les images des pages sont envoyés à l'API Anthropic pour l'extraction. Sans cette clé, le traitement reste entièrement local (PyMuPDF, OCR Tesseract, heuristiques).
- **Dépôt GitHub** : il ne contient que le code (aucune donnée, aucune clé). Il est recommandé de le passer en privé (*GitHub › Settings › General › Change visibility*).

## 3. Vercel

1. Poussez ce dépôt sur GitHub, puis *Vercel › Add New › Project* › importez le dépôt.
2. **Root Directory** : `apps/web` (framework Next.js détecté automatiquement, laissez « Include files outside the root directory » activé pour le workspace npm).
3. Ajoutez les variables du tableau ci-dessus (*Settings › Environment Variables*), puis *Deploy*.
4. Reportez l'URL obtenue dans Supabase (*Site URL*).

## 4. Worker Python continu (optionnel)

Par défaut, rien à installer : le traitement tourne sur Vercel tant que l'appli est ouverte
(il faut seulement `SUPABASE_SERVICE_ROLE_KEY` dans les variables Vercel). Le worker continu
ci-dessous ajoute l'OCR Tesseract et traite même onglet fermé. Il peut y en avoir plusieurs
(chacun avec un `WORKER_ID` différent), la file SQL gère la concurrence (`FOR UPDATE SKIP LOCKED`).

**Docker (Railway, Render « Background Worker », Fly.io, VPS…)**
```bash
cp apps/worker/.env.example apps/worker/.env      # renseigner les valeurs
docker build -f apps/worker/Dockerfile -t amiante-worker .   # depuis la racine du dépôt
docker run --env-file apps/worker/.env --restart unless-stopped amiante-worker
```

**Poste local (Windows / macOS / Linux)**
```bash
cd apps/web               # le paquet worker/ est ici
python -m venv .venv
# Windows : .venv\Scripts\activate    —   macOS/Linux : source .venv/bin/activate
pip install -r ../worker/requirements.txt
cp ../worker/.env.example .env            # renseigner les valeurs (fichier ignoré par git)
python -m worker.main
```
OCR local : installez Tesseract + la langue française (`tesseract-ocr-fra`), sinon les pages
scannées sont signalées « lecture vision recommandée » (ou lues par Claude si la clé est fournie).

Sans `ANTHROPIC_API_KEY`, le recensement se fait par règles : plus prudent, davantage de lignes
« À vérifier ». Avec la clé, chaque valeur proposée par Claude est **revérifiée contre le texte
du PDF** (extrait littéral obligatoire, références recherchées dans la page) ; toute valeur non
retrouvée est remplacée par « À vérifier / Non précisé » et journalisée.

## 5. Lancement local

```bash
npm install
cp .env.example apps/web/.env.local     # renseigner les valeurs
npm run dev                              # http://localhost:3000
# dans un autre terminal : le worker (section 4)
```
Avec Supabase en local : `supabase start` puis `supabase db reset` (applique les migrations),
et utilisez les URL/clés affichées.

Vérifications : `npm run typecheck` et `npm run build`.

---

## Utilisation

1. **Bâtiments** : créer, ouvrir, renommer, supprimer. La suppression exige de saisir le nom
   exact ; elle efface les PDF, croquis, exports (Storage) puis toutes les données (cascade SQL).
   Si le nettoyage du stockage échoue, le bâtiment reste verrouillé et la suppression peut être relancée.
2. **Documents & traitements** : glisser tous les PDF. Un fichier identique (même SHA-256)
   n'est pas retraité automatiquement mais signalé (« Traiter quand même »). Suivi en direct
   de chaque passe, journal, relance des pages en échec. Type / n° / date du rapport corrigeables
   (la correction se propage aux matériaux qui en héritaient).
3. **Matériaux** : tableau filtrable, statut (Amianté / Non amianté / À vérifier), mode de
   conclusion (Analyse / Jugement personnel / Document technique / À vérifier), analyse ou
   justification, dossier, date, rapport, page (lien vers la page du PDF), extrait source.
   Correction manuelle et ajout de lignes.
4. **Doublons à trancher** : rien n'est fusionné en silence. Actions : *Conserver le plus
   récent*, *Conserver les deux*, *Fusionner* (refusée si statuts contradictoires, conflits
   journalisés), *À vérifier*. Toute décision est annulable (état exact restauré).
5. **Journal d'anomalies** : gravité, motif, rapport, page (lien direct), extrait ; résolution avec note.
6. **Croquis & pièces** : galerie des plans/croquis (aperçu, rapport, date, page, légende),
   listing consolidé des pièces et repères, export `.xlsx`, `.docx` et archive `.zip` des images.
7. **Export** :
   - *Modèles* (menu « Modèles d'export ») : déposez votre `.xlsx` ou `.docx`, indiquez la
     ligne d'en-tête, la première ligne de données (qui sert de modèle de style) et, pour chaque
     colonne, le champ exporté (lettre Excel ou n° de cellule Word). Les colonnes non mappées
     et l'en-tête ne sont jamais modifiés : **aucun décalage**.
   - **Copier le tableau pour Word** : tableau HTML propre (bordures simples, aucune cellule
     fusionnée) à coller avec Ctrl+V dans le Word de votre logiciel métier.
   - **Hyperliens « petit œil »** : dans le .docx / la copie, l'icône œil pointe vers le signet
     `R_<n° de dossier>` (rapport) ou, à défaut, `A_<n° d'analyse>` ; la liste des signets attendus
     et des lignes non liées est affichée. Pour un **PDF final**, déposez-le : le worker PyMuPDF
     pose les liens vers la première page strictement après la borne (ex. `> 122`) contenant le
     n° de rapport (sinon la référence d'analyse) et liste les lignes non liées.

## Sécurité

- RLS sur toutes les tables : chaque ligne est rattachée à un bâtiment dont l'utilisateur est propriétaire.
- Écritures du pipeline uniquement via fonctions `SECURITY DEFINER` (droits d'exécution restreints) ou par le worker (`service_role`).
- Buckets privés ; accès par URL signées de courte durée.
- Inscriptions désactivées + liste `ALLOWED_EMAILS` vérifiée par `proxy.ts` sur chaque requête.
