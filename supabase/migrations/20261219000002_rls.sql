-- =====================================================================
--  Migration 2/4 : Row Level Security
--  Règle : un utilisateur ne voit que les bâtiments dont il est propriétaire
--  et tout ce qui en dépend. Les écritures du pipeline passent par des
--  fonctions SECURITY DEFINER (migration 4) ou par le worker (service_role).
-- =====================================================================

create or replace function public.is_building_owner(p_building_id uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.buildings b
    where b.id = p_building_id
      and b.owner_id = auth.uid()
  );
$$;

-- Propriétaire ET bâtiment non en cours de suppression (pour les écritures)
create or replace function public.can_write_building(p_building_id uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1 from public.buildings b
    where b.id = p_building_id
      and b.owner_id = auth.uid()
      and not b.deleting
  );
$$;

revoke all on function public.is_building_owner(uuid) from public;
revoke all on function public.can_write_building(uuid) from public;
grant execute on function public.is_building_owner(uuid) to authenticated, service_role;
grant execute on function public.can_write_building(uuid) to authenticated, service_role;

alter table public.buildings            enable row level security;
alter table public.documents            enable row level security;
alter table public.document_pages       enable row level security;
alter table public.jobs                 enable row level security;
alter table public.job_passes           enable row level security;
alter table public.job_tasks            enable row level security;
alter table public.job_events           enable row level security;
alter table public.materials            enable row level security;
alter table public.duplicate_candidates enable row level security;
alter table public.anomalies            enable row level security;
alter table public.sketches             enable row level security;
alter table public.rooms                enable row level security;
alter table public.export_templates     enable row level security;
alter table public.exports              enable row level security;

-- Aucun accès anonyme
revoke all on all tables in schema public from anon;

-- ---------------------------------------------------------------------
--  buildings
-- ---------------------------------------------------------------------
create policy buildings_select on public.buildings
  for select to authenticated using (owner_id = auth.uid());

create policy buildings_insert on public.buildings
  for insert to authenticated with check (owner_id = auth.uid() and not deleting);

create policy buildings_update on public.buildings
  for update to authenticated
  using (owner_id = auth.uid() and not deleting)
  with check (owner_id = auth.uid());

-- La suppression n'est possible qu'après begin_building_deletion() (deleting = true),
-- pour garantir que le Storage est nettoyé par la route serveur.
create policy buildings_delete on public.buildings
  for delete to authenticated using (owner_id = auth.uid() and deleting);

-- ---------------------------------------------------------------------
--  documents
-- ---------------------------------------------------------------------
create policy documents_select on public.documents
  for select to authenticated using (public.is_building_owner(building_id));
create policy documents_insert on public.documents
  for insert to authenticated with check (public.can_write_building(building_id));
create policy documents_update on public.documents
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));

-- ---------------------------------------------------------------------
--  Lecture seule côté utilisateur : pages, pipeline, journal
-- ---------------------------------------------------------------------
create policy document_pages_select on public.document_pages
  for select to authenticated using (public.is_building_owner(building_id));
create policy jobs_select on public.jobs
  for select to authenticated using (public.is_building_owner(building_id));
create policy job_passes_select on public.job_passes
  for select to authenticated using (public.is_building_owner(building_id));
create policy job_tasks_select on public.job_tasks
  for select to authenticated using (public.is_building_owner(building_id));
create policy job_events_select on public.job_events
  for select to authenticated using (public.is_building_owner(building_id));

-- ---------------------------------------------------------------------
--  materials : lecture + corrections manuelles
-- ---------------------------------------------------------------------
create policy materials_select on public.materials
  for select to authenticated using (public.is_building_owner(building_id));
create policy materials_insert on public.materials
  for insert to authenticated with check (public.can_write_building(building_id));
create policy materials_update on public.materials
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));

-- ---------------------------------------------------------------------
--  duplicate_candidates : lecture + décision
-- ---------------------------------------------------------------------
create policy duplicate_candidates_select on public.duplicate_candidates
  for select to authenticated using (public.is_building_owner(building_id));
create policy duplicate_candidates_update on public.duplicate_candidates
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));

-- ---------------------------------------------------------------------
--  anomalies : lecture + résolution + ajout manuel
-- ---------------------------------------------------------------------
create policy anomalies_select on public.anomalies
  for select to authenticated using (public.is_building_owner(building_id));
create policy anomalies_insert on public.anomalies
  for insert to authenticated with check (public.can_write_building(building_id));
create policy anomalies_update on public.anomalies
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));

-- ---------------------------------------------------------------------
--  sketches / rooms : lecture + édition (légende, repère)
-- ---------------------------------------------------------------------
create policy sketches_select on public.sketches
  for select to authenticated using (public.is_building_owner(building_id));
create policy sketches_update on public.sketches
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));

create policy rooms_select on public.rooms
  for select to authenticated using (public.is_building_owner(building_id));
create policy rooms_insert on public.rooms
  for insert to authenticated with check (public.can_write_building(building_id));
create policy rooms_update on public.rooms
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));
create policy rooms_delete on public.rooms
  for delete to authenticated using (public.can_write_building(building_id));

-- ---------------------------------------------------------------------
--  export_templates : propriété directe
-- ---------------------------------------------------------------------
create policy export_templates_all on public.export_templates
  for all to authenticated
  using (owner_id = auth.uid())
  with check (owner_id = auth.uid());

-- ---------------------------------------------------------------------
--  exports
-- ---------------------------------------------------------------------
create policy exports_select on public.exports
  for select to authenticated using (public.is_building_owner(building_id));
create policy exports_insert on public.exports
  for insert to authenticated with check (public.can_write_building(building_id));
create policy exports_delete on public.exports
  for delete to authenticated using (public.can_write_building(building_id));
