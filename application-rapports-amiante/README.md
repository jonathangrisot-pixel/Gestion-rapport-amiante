# Amiante Manager

Application de gestion, d'extraction et d'audit documentaire
de rapports amiante :

- DTA
- Repérage avant travaux
- Repérage avant démolition

## Architecture

Backend :
- Python 3.11+
- FastAPI
- SQLAlchemy 2
- SQLite
- PyMuPDF
- Pydantic
- HTTPX
- OpenAI-compatible API

Frontend :
- React
- Vite
- TypeScript
- Tailwind CSS

## Configuration

Copier le fichier d'environnement :

    cp .env.example .env

Modifier les paramètres nécessaires.

Pour activer l'IA :

    AI_ENABLED=true
    AI_API_KEY=your-api-key
    AI_MODEL=gpt-4.1

Sans clé API, l'extraction textuelle locale reste disponible.
Les analyses IA ne sont pas simulées.

## Installation du backend

Se placer dans le dossier backend :

    cd backend

Créer un environnement virtuel :

    python -m venv .venv

Linux / macOS :

    source .venv/bin/activate

Windows PowerShell :

    .venv\Scripts\Activate.ps1

Installer les dépendances :

    pip install -e ".[dev]"

Lancer l'API :

    uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

Documentation interactive :

    http://127.0.0.1:8000/docs

État de santé :

    http://127.0.0.1:8000/health

## Base de données

La base SQLite est créée automatiquement au premier démarrage.

Emplacement par défaut :

    storage/amiante_manager.db

Pour utiliser les migrations Alembic après configuration :

    cd backend
    alembic revision --autogenerate -m "Initial schema"
    alembic upgrade head

Ne pas exécuter simultanément create_all et une migration initiale
sur une base déjà créée sans vérifier son état.

## Tests

Depuis le dossier backend :

    pytest -v

Avec couverture :

    pytest --cov=app --cov-report=term-missing

## API disponible dans le Lot 1

### Projets

POST /api/projects

GET /api/projects

GET /api/projects/{project_id}

PATCH /api/projects/{project_id}

### Rapports

POST /api/reports/projects/{project_id}/upload

GET /api/reports/projects/{project_id}

GET /api/reports/{report_id}

POST /api/reports/{report_id}/process

POST /api/reports/{report_id}/retry-failed

GET /api/reports/{report_id}/progress

### Matériaux

GET /api/materials/reports/{report_id}

PATCH /api/materials/{material_id}

### Doublons

GET /api/duplicates/projects/{project_id}

POST /api/duplicates/projects/{project_id}/decisions

GET /api/duplicates/projects/{project_id}/pending-count

### Croquis

GET /api/sketches/reports/{report_id}

### Exports

GET /api/exports/projects/{project_id}

## Règles documentaires

Une information absente, illisible ou ambiguë ne doit jamais être
remplacée par une valeur inventée.

Valeur par défaut :

    À vérifier / Non précisé

Statuts possibles :

    Amianté
    Non amianté
    À vérifier

Modes de conclusion :

    Analyse
    Jugement personnel
    Document technique
    À vérifier

Les matériaux extraits automatiquement ne sont pas considérés
comme validés par un opérateur.

## Stockage

Les données générées sont stockées dans :

    storage/projects/{project_id}/

La suppression complète d'un projet devra également supprimer
ses fichiers physiques, ses rendus, ses extractions et ses exports.

## Sécurité

Cette première version est destinée à un déploiement local
ou à un environnement contrôlé.

Avant toute exposition sur Internet, prévoir notamment :

- Authentification et gestion des utilisateurs.
- Autorisations par projet.
- Protection des secrets.
- Protection CSRF si authentification par cookies.
- Limitation des imports.
- Antivirus et validation des fichiers.
- Sauvegardes.
- Journalisation des opérations.
- Politique de conservation des données.

## Roadmap

Lot 1 :
- Configuration.
- Base de données.
- Schémas.
- Pipeline PDF multi-passes.
- Extraction et audit IA.
- Première API.

Lot 2 :
- Gestion complète des projets.
- Suppression en cascade des fichiers.
- Gestion avancée des rapports.
- Interface React.
- Validation des matériaux.
- Détection et arbitrage des doublons.
- Suivi des traitements.

Lot 3 :
- Extraction des croquis et plans.
- Gestion des pièces.
- Import des templates Excel et Word.
- Correspondances de cellules configurables.
- Exports matériaux.
- Exports pièces et croquis.
- Hyperliens internes et signets.
- Contrôle des lignes non liées.
- Tests et documentation finale.