-- =====================================================================
--  Reprise d'historique amiante (DTA / RAT / RAD)
--  Migration 1/4 : extensions, types, tables, index, triggers
-- =====================================================================

create extension if not exists pgcrypto with schema extensions;
create extension if not exists pg_trgm with schema extensions;

-- ---------------------------------------------------------------------
--  Types énumérés
-- ---------------------------------------------------------------------
create type public.report_type as enum ('DTA', 'RAT', 'RAD', 'AUTRE', 'A_VERIFIER');

create type public.material_status as enum ('AMIANTE', 'NON_AMIANTE', 'A_VERIFIER');

create type public.conclusion_mode as enum ('ANALYSE', 'JUGEMENT_PERSONNEL', 'DOCUMENT_TECHNIQUE', 'A_VERIFIER');

create type public.document_status as enum ('uploaded', 'processing', 'processed', 'needs_attention', 'error', 'cancelled');

create type public.job_status as enum ('queued', 'running', 'needs_attention', 'done', 'cancelled', 'failed');

create type public.pass_status as enum ('pending', 'running', 'done', 'partial_failed', 'done_with_errors', 'cancelled');

create type public.task_status as enum ('pending', 'running', 'done', 'failed', 'cancelled');

create type public.duplicate_decision as enum ('PENDING', 'KEEP_LATEST', 'KEEP_BOTH', 'MERGE', 'A_VERIFIER');

create type public.anomaly_severity as enum ('info', 'warning', 'critical');

create type public.text_source as enum ('native', 'ocr', 'vision', 'none');

create type public.export_format as enum ('xlsx', 'docx', 'pdf', 'html', 'zip');

-- ---------------------------------------------------------------------
--  Utilitaires
-- ---------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

-- Conversion sûre texte -> uuid (null si invalide). Utilisée par les policies Storage.
create or replace function public.try_uuid(p_value text)
returns uuid
language plpgsql
immutable
as $$
begin
  if p_value is null or p_value !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    return null;
  end if;
  return p_value::uuid;
end;
$$;

-- ---------------------------------------------------------------------
--  Bâtiments (= projets)
-- ---------------------------------------------------------------------
create table public.buildings (
  id          uuid primary key default gen_random_uuid(),
  owner_id    uuid not null default auth.uid() references auth.users (id) on delete cascade,
  name        text not null check (char_length(btrim(name)) between 1 and 200),
  address     text,
  reference   text,
  notes       text,
  -- Positionné à true au début d'une suppression définitive : bloque toute écriture
  -- et permet de relancer une suppression interrompue (ex. échec Storage).
  deleting    boolean not null default false,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index buildings_owner_idx on public.buildings (owner_id, created_at desc);
create trigger buildings_updated_at before update on public.buildings
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
--  Documents PDF (rapports sources)
-- ---------------------------------------------------------------------
create table public.documents (
  id               uuid primary key default gen_random_uuid(),
  building_id      uuid not null references public.buildings (id) on delete cascade,
  file_name        text not null,
  storage_path     text not null unique,           -- chemin dans le bucket "pdfs"
  file_size        bigint,
  sha256           text,                            -- empreinte pour détecter les doublons exacts de fichier
  page_count       integer check (page_count is null or page_count >= 0),
  -- Métadonnées du rapport : null = "À vérifier / Non précisé" (jamais inventées)
  report_type      public.report_type not null default 'A_VERIFIER',
  dossier_number   text,
  report_date      date,
  report_date_raw  text,                            -- date telle que lue dans le PDF
  operator_name    text,
  metadata_source  jsonb not null default '{}'::jsonb, -- page + extrait justifiant chaque métadonnée
  status           public.document_status not null default 'uploaded',
  duplicate_of     uuid references public.documents (id) on delete set null,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);
create index documents_building_idx on public.documents (building_id, created_at);
create index documents_sha_idx on public.documents (building_id, sha256);
create trigger documents_updated_at before update on public.documents
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
--  Pages extraites (passe 1)
-- ---------------------------------------------------------------------
create table public.document_pages (
  id                  uuid primary key default gen_random_uuid(),
  document_id         uuid not null references public.documents (id) on delete cascade,
  building_id         uuid not null references public.buildings (id) on delete cascade,
  page_number         integer not null check (page_number >= 1),
  native_text         text,
  ocr_text            text,
  vision_text         text,
  text_source         public.text_source not null default 'none',
  char_count          integer not null default 0,
  image_count         integer not null default 0,
  drawing_count       integer not null default 0,
  has_table           boolean not null default false,
  is_lab_page         boolean not null default false,
  is_sketch_candidate boolean not null default false,
  needs_vision        boolean not null default false,
  extraction_notes    text[] not null default '{}',
  extracted_at        timestamptz not null default now(),
  unique (document_id, page_number)
);
create index document_pages_building_idx on public.document_pages (building_id);
create index document_pages_flags_idx on public.document_pages (document_id) where is_lab_page or is_sketch_candidate or needs_vision;

-- ---------------------------------------------------------------------
--  Pipeline : jobs / passes / tâches (lots de pages) / journal
-- ---------------------------------------------------------------------
create table public.jobs (
  id            uuid primary key default gen_random_uuid(),
  building_id   uuid not null references public.buildings (id) on delete cascade,
  document_id   uuid not null references public.documents (id) on delete cascade,
  status        public.job_status not null default 'queued',
  passes        integer[] not null,
  current_pass  integer,
  batch_size    integer not null default 10 check (batch_size between 1 and 200),
  last_error    text,
  created_at    timestamptz not null default now(),
  started_at    timestamptz,
  finished_at   timestamptz,
  updated_at    timestamptz not null default now()
);
create index jobs_building_idx on public.jobs (building_id, created_at desc);
create index jobs_document_idx on public.jobs (document_id);
create unique index jobs_one_active_per_document on public.jobs (document_id)
  where status in ('queued', 'running', 'needs_attention');
create trigger jobs_updated_at before update on public.jobs
  for each row execute function public.set_updated_at();

create table public.job_passes (
  id            uuid primary key default gen_random_uuid(),
  job_id        uuid not null references public.jobs (id) on delete cascade,
  building_id   uuid not null references public.buildings (id) on delete cascade,
  pass_number   integer not null check (pass_number between 0 and 9),
  name          text not null,
  status        public.pass_status not null default 'pending',
  total_tasks   integer not null default 0,
  done_tasks    integer not null default 0,
  failed_tasks  integer not null default 0,
  started_at    timestamptz,
  finished_at   timestamptz,
  updated_at    timestamptz not null default now(),
  unique (job_id, pass_number)
);
create index job_passes_building_idx on public.job_passes (building_id);
create trigger job_passes_updated_at before update on public.job_passes
  for each row execute function public.set_updated_at();

create table public.job_tasks (
  id            uuid primary key default gen_random_uuid(),
  job_id        uuid not null references public.jobs (id) on delete cascade,
  job_pass_id   uuid not null references public.job_passes (id) on delete cascade,
  building_id   uuid not null references public.buildings (id) on delete cascade,
  document_id   uuid not null references public.documents (id) on delete cascade,
  pass_number   integer not null,
  page_from     integer check (page_from is null or page_from >= 1),
  page_to       integer check (page_to is null or page_to >= page_from),
  status        public.task_status not null default 'pending',
  attempts      integer not null default 0,
  max_attempts  integer not null default 3 check (max_attempts >= 1),
  available_at  timestamptz not null default now(),
  locked_by     text,
  locked_at     timestamptz,
  last_error    text,
  result        jsonb,
  created_at    timestamptz not null default now(),
  finished_at   timestamptz,
  updated_at    timestamptz not null default now()
);
create index job_tasks_queue_idx on public.job_tasks (available_at, created_at) where status = 'pending';
create index job_tasks_running_idx on public.job_tasks (locked_at) where status = 'running';
create index job_tasks_pass_idx on public.job_tasks (job_pass_id, status);
create index job_tasks_building_idx on public.job_tasks (building_id);
create trigger job_tasks_updated_at before update on public.job_tasks
  for each row execute function public.set_updated_at();

create table public.job_events (
  id           bigint generated always as identity primary key,
  job_id       uuid not null references public.jobs (id) on delete cascade,
  building_id  uuid not null references public.buildings (id) on delete cascade,
  task_id      uuid references public.job_tasks (id) on delete set null,
  level        text not null default 'info' check (level in ('info', 'warning', 'error')),
  message      text not null,
  data         jsonb not null default '{}'::jsonb,
  created_at   timestamptz not null default now()
);
create index job_events_job_idx on public.job_events (job_id, created_at desc);
create index job_events_building_idx on public.job_events (building_id);

-- ---------------------------------------------------------------------
--  Matériaux / prélèvements (traçabilité complète)
-- ---------------------------------------------------------------------
create table public.materials (
  id                 uuid primary key default gen_random_uuid(),
  building_id        uuid not null references public.buildings (id) on delete cascade,
  document_id        uuid not null references public.documents (id) on delete cascade,
  material           text not null default 'À vérifier / Non précisé',
  material_type      text,
  location           text,
  room               text,
  sample_ref         text,          -- n° de prélèvement tel que lu
  lab_ref            text,          -- n° labo / n° d'analyse
  status             public.material_status not null default 'A_VERIFIER',
  conclusion_mode    public.conclusion_mode not null default 'A_VERIFIER',
  justification      text,          -- notice, document technique, mention opérateur...
  justification_ref  text,          -- référence de la justification (n° doc, notice)
  dossier_number     text,
  report_date        date,
  report_type        public.report_type not null default 'A_VERIFIER',
  source_page        integer,
  source_excerpt     text,
  extraction_pass    integer,
  confidence         numeric(4, 3) check (confidence is null or (confidence >= 0 and confidence <= 1)),
  uncertain_fields   text[] not null default '{}',
  is_active          boolean not null default true,   -- false si écarté par une décision de doublon
  merged_into        uuid references public.materials (id) on delete set null,
  created_at         timestamptz not null default now(),
  updated_at         timestamptz not null default now()
);
create index materials_building_idx on public.materials (building_id, is_active);
create index materials_document_idx on public.materials (document_id);
create index materials_sample_idx on public.materials (building_id, sample_ref);
create index materials_material_trgm on public.materials using gin (material extensions.gin_trgm_ops);
create trigger materials_updated_at before update on public.materials
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
--  Doublons à trancher (jamais de fusion silencieuse)
-- ---------------------------------------------------------------------
create table public.duplicate_candidates (
  id                uuid primary key default gen_random_uuid(),
  building_id       uuid not null references public.buildings (id) on delete cascade,
  material_a        uuid not null references public.materials (id) on delete cascade,
  material_b        uuid not null references public.materials (id) on delete cascade,
  score             numeric(4, 3),
  reasons           text[] not null default '{}',
  decision          public.duplicate_decision not null default 'PENDING',
  kept_material_id  uuid references public.materials (id) on delete set null,
  note              text,
  decided_at        timestamptz,
  created_at        timestamptz not null default now(),
  check (material_a <> material_b),
  unique (material_a, material_b)
);
create index duplicate_candidates_building_idx on public.duplicate_candidates (building_id, decision);

-- ---------------------------------------------------------------------
--  Journal d'anomalies / incertitudes (page + extrait + motif)
-- ---------------------------------------------------------------------
create table public.anomalies (
  id               uuid primary key default gen_random_uuid(),
  building_id      uuid not null references public.buildings (id) on delete cascade,
  document_id      uuid references public.documents (id) on delete cascade,
  job_id           uuid references public.jobs (id) on delete set null,
  material_id      uuid references public.materials (id) on delete cascade,
  pass_number      integer,
  page_number      integer,
  category         text not null,      -- ex. 'pages_non_traitees', 'tableau_coupe', 'numero_tronque', 'chronologie', 'champ_non_precise'
  severity         public.anomaly_severity not null default 'warning',
  reason           text not null,
  excerpt          text,
  resolved         boolean not null default false,
  resolution_note  text,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);
create index anomalies_building_idx on public.anomalies (building_id, resolved, severity);
create trigger anomalies_updated_at before update on public.anomalies
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
--  Croquis / plans et listing des pièces
-- ---------------------------------------------------------------------
create table public.sketches (
  id            uuid primary key default gen_random_uuid(),
  building_id   uuid not null references public.buildings (id) on delete cascade,
  document_id   uuid not null references public.documents (id) on delete cascade,
  page_number   integer not null,
  storage_path  text not null unique,     -- chemin dans le bucket "croquis"
  caption       text,
  width         integer,
  height        integer,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create index sketches_building_idx on public.sketches (building_id);
create trigger sketches_updated_at before update on public.sketches
  for each row execute function public.set_updated_at();

create table public.rooms (
  id            uuid primary key default gen_random_uuid(),
  building_id   uuid not null references public.buildings (id) on delete cascade,
  document_id   uuid references public.documents (id) on delete cascade,
  name          text not null,
  level         text,
  marker        text,                      -- repère associé
  source_page   integer,
  source_excerpt text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create index rooms_building_idx on public.rooms (building_id);
create trigger rooms_updated_at before update on public.rooms
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------
--  Modèles d'export et exports générés
-- ---------------------------------------------------------------------
create table public.export_templates (
  id            uuid primary key default gen_random_uuid(),
  owner_id      uuid not null default auth.uid() references auth.users (id) on delete cascade,
  name          text not null,
  format        public.export_format not null check (format in ('xlsx', 'docx')),
  storage_path  text,                      -- fichier modèle dans le bucket "exports" (_templates/<uid>/...)
  mapping       jsonb not null default '{"columns": []}'::jsonb,
  header_row    integer not null default 1,
  start_row     integer not null default 2,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create index export_templates_owner_idx on public.export_templates (owner_id);
create trigger export_templates_updated_at before update on public.export_templates
  for each row execute function public.set_updated_at();

create table public.exports (
  id            uuid primary key default gen_random_uuid(),
  building_id   uuid not null references public.buildings (id) on delete cascade,
  template_id   uuid references public.export_templates (id) on delete set null,
  format        public.export_format not null,
  storage_path  text not null,             -- chemin dans le bucket "exports"
  options       jsonb not null default '{}'::jsonb,
  unlinked_rows jsonb not null default '[]'::jsonb,
  created_at    timestamptz not null default now()
);
create index exports_building_idx on public.exports (building_id, created_at desc);
