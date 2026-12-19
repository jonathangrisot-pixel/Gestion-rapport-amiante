-- =====================================================================
--  Migration 5 : passe 3 en tâche unique, décisions de doublons,
--  suppression de documents, demandes d'hyperliens PDF (« petit œil »)
-- =====================================================================

-- ---------------------------------------------------------------------
--  Passe 3 (audit croisé) : une seule tâche couvrant tout le document,
--  pour détecter les tableaux coupés entre lots et la chronologie.
-- ---------------------------------------------------------------------
create or replace function public.plan_pass_tasks(p_pass_id uuid, p_page_count integer, p_batch_size integer)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  v_pass  public.job_passes;
  v_job   public.jobs;
  v_count integer;
  v_step  integer;
begin
  select * into v_pass from public.job_passes where id = p_pass_id;
  select * into v_job from public.jobs where id = v_pass.job_id;

  v_step := case when v_pass.pass_number = 3 then greatest(p_page_count, 1) else p_batch_size end;

  insert into public.job_tasks (job_id, job_pass_id, building_id, document_id, pass_number, page_from, page_to)
  select v_job.id, v_pass.id, v_job.building_id, v_job.document_id, v_pass.pass_number,
         s, least(s + v_step - 1, p_page_count)
  from generate_series(1, greatest(p_page_count, 0), v_step) as s;

  get diagnostics v_count = row_count;

  update public.job_passes
     set total_tasks = v_count, done_tasks = 0, failed_tasks = 0
   where id = p_pass_id;

  return v_count;
end;
$$;
revoke all on function public.plan_pass_tasks(uuid, integer, integer) from public, anon, authenticated;

-- ---------------------------------------------------------------------
--  Suppression d'un document (la route serveur nettoie le Storage)
-- ---------------------------------------------------------------------
create policy documents_delete on public.documents
  for delete to authenticated using (public.can_write_building(building_id));

-- ---------------------------------------------------------------------
--  Doublons : décision traçable et réversible
-- ---------------------------------------------------------------------
alter table public.duplicate_candidates add column if not exists snapshot jsonb;

create or replace function public.decide_duplicate(
  p_candidate_id uuid,
  p_decision public.duplicate_decision,
  p_note text default null
)
returns public.duplicate_candidates
language plpgsql
security definer
set search_path = public
as $$
declare
  v_dc     public.duplicate_candidates;
  v_a      public.materials;
  v_b      public.materials;
  v_keep   public.materials;
  v_drop   public.materials;
  v_field  text;
  v_kv     text;
  v_dv     text;
  v_conflicts text[] := '{}';
  v_set    jsonb := '{}'::jsonb;
begin
  select * into v_dc from public.duplicate_candidates where id = p_candidate_id for update;
  if not found then
    raise exception 'Doublon introuvable' using errcode = 'P0002';
  end if;
  if not public.can_write_building(v_dc.building_id) then
    raise exception 'Accès refusé' using errcode = '42501';
  end if;
  if v_dc.decision <> 'PENDING' then
    raise exception 'Ce doublon est déjà tranché : annulez la décision avant d''en prendre une autre' using errcode = '22023';
  end if;
  if p_decision = 'PENDING' then
    raise exception 'Décision invalide' using errcode = '22023';
  end if;

  select * into v_a from public.materials where id = v_dc.material_a for update;
  select * into v_b from public.materials where id = v_dc.material_b for update;

  update public.duplicate_candidates
     set snapshot = jsonb_build_object('a', to_jsonb(v_a), 'b', to_jsonb(v_b))
   where id = p_candidate_id;

  if p_decision in ('KEEP_LATEST', 'MERGE') then
    if v_a.report_date is not null and v_b.report_date is not null and v_a.report_date <> v_b.report_date then
      if v_a.report_date > v_b.report_date then v_keep := v_a; v_drop := v_b; else v_keep := v_b; v_drop := v_a; end if;
    elsif p_decision = 'KEEP_LATEST' then
      raise exception 'Dates de rapport non précisées ou identiques : impossible de désigner le plus récent. Choisissez « Fusionner », « Conserver les deux » ou « À vérifier ».'
        using errcode = '22023';
    else
      v_keep := v_a; v_drop := v_b;
    end if;
  end if;

  if p_decision = 'KEEP_LATEST' then
    update public.materials set is_active = false where id = v_drop.id;

  elsif p_decision = 'MERGE' then
    if v_keep.status <> 'A_VERIFIER' and v_drop.status <> 'A_VERIFIER' and v_keep.status <> v_drop.status then
      raise exception 'Statuts contradictoires (% / %) : fusion refusée. Utilisez « À vérifier » ou « Conserver les deux ».',
        v_keep.status, v_drop.status using errcode = '22023';
    end if;

    foreach v_field in array array['material', 'material_type', 'location', 'room', 'sample_ref', 'lab_ref',
                                   'justification', 'justification_ref', 'dossier_number'] loop
      v_kv := nullif(nullif(btrim(to_jsonb(v_keep) ->> v_field), ''), 'À vérifier / Non précisé');
      v_dv := nullif(nullif(btrim(to_jsonb(v_drop) ->> v_field), ''), 'À vérifier / Non précisé');
      if v_kv is null and v_dv is not null then
        v_set := v_set || jsonb_build_object(v_field, v_dv);
      elsif v_kv is not null and v_dv is not null and lower(v_kv) <> lower(v_dv) then
        v_conflicts := v_conflicts || format('%s : « %s » / « %s »', v_field, v_kv, v_dv);
      end if;
    end loop;

    update public.materials m
       set material          = coalesce(v_set ->> 'material', m.material),
           material_type     = coalesce(v_set ->> 'material_type', m.material_type),
           location          = coalesce(v_set ->> 'location', m.location),
           room              = coalesce(v_set ->> 'room', m.room),
           sample_ref        = coalesce(v_set ->> 'sample_ref', m.sample_ref),
           lab_ref           = coalesce(v_set ->> 'lab_ref', m.lab_ref),
           justification     = coalesce(v_set ->> 'justification', m.justification),
           justification_ref = coalesce(v_set ->> 'justification_ref', m.justification_ref),
           dossier_number    = coalesce(v_set ->> 'dossier_number', m.dossier_number),
           status            = case when m.status = 'A_VERIFIER' then v_drop.status else m.status end,
           conclusion_mode   = case when m.conclusion_mode = 'A_VERIFIER' then v_drop.conclusion_mode else m.conclusion_mode end
     where m.id = v_keep.id;

    update public.materials set is_active = false, merged_into = v_keep.id where id = v_drop.id;

    if array_length(v_conflicts, 1) > 0 then
      insert into public.anomalies (building_id, document_id, material_id, category, severity, reason, excerpt)
      values (v_dc.building_id, v_keep.document_id, v_keep.id, 'fusion_conflit', 'warning',
              'Fusion de doublon : valeurs divergentes conservées sur la ligne retenue, à contrôler',
              array_to_string(v_conflicts, E'\n'));
    end if;

  elsif p_decision = 'A_VERIFIER' then
    update public.materials
       set uncertain_fields = (select array_agg(distinct f) from unnest(uncertain_fields || array['doublon']) f)
     where id in (v_a.id, v_b.id);
  end if;

  update public.duplicate_candidates
     set decision = p_decision,
         kept_material_id = case when p_decision in ('KEEP_LATEST', 'MERGE') then v_keep.id end,
         note = p_note,
         decided_at = now()
   where id = p_candidate_id
  returning * into v_dc;

  return v_dc;
end;
$$;

-- Annule une décision : restaure l'état exact des deux lignes avant décision.
create or replace function public.reset_duplicate(p_candidate_id uuid)
returns public.duplicate_candidates
language plpgsql
security definer
set search_path = public
as $$
declare
  v_dc public.duplicate_candidates;
  v_side text;
  v_row public.materials;
begin
  select * into v_dc from public.duplicate_candidates where id = p_candidate_id for update;
  if not found then
    raise exception 'Doublon introuvable' using errcode = 'P0002';
  end if;
  if not public.can_write_building(v_dc.building_id) then
    raise exception 'Accès refusé' using errcode = '42501';
  end if;
  if v_dc.decision = 'PENDING' or v_dc.snapshot is null then
    return v_dc;
  end if;

  foreach v_side in array array['a', 'b'] loop
    v_row := jsonb_populate_record(null::public.materials, v_dc.snapshot -> v_side);
    update public.materials m
       set material = v_row.material, material_type = v_row.material_type, location = v_row.location,
           room = v_row.room, sample_ref = v_row.sample_ref, lab_ref = v_row.lab_ref,
           status = v_row.status, conclusion_mode = v_row.conclusion_mode,
           justification = v_row.justification, justification_ref = v_row.justification_ref,
           dossier_number = v_row.dossier_number, uncertain_fields = v_row.uncertain_fields,
           is_active = v_row.is_active, merged_into = v_row.merged_into
     where m.id = v_row.id;
  end loop;

  update public.duplicate_candidates
     set decision = 'PENDING', kept_material_id = null, decided_at = null, snapshot = null
   where id = p_candidate_id
  returning * into v_dc;
  return v_dc;
end;
$$;

revoke all on function public.decide_duplicate(uuid, public.duplicate_decision, text) from public, anon;
revoke all on function public.reset_duplicate(uuid) from public, anon;
grant execute on function public.decide_duplicate(uuid, public.duplicate_decision, text) to authenticated;
grant execute on function public.reset_duplicate(uuid) to authenticated;

-- ---------------------------------------------------------------------
--  Hyperliens « petit œil » dans un PDF final (traités par le worker PyMuPDF)
-- ---------------------------------------------------------------------
create table public.pdf_link_requests (
  id            uuid primary key default gen_random_uuid(),
  building_id   uuid not null references public.buildings (id) on delete cascade,
  source_path   text not null,                 -- PDF final déposé dans le bucket "exports"
  result_path   text,                          -- PDF avec liens, bucket "exports"
  min_page      integer not null default 1 check (min_page >= 1),   -- cible strictement > min_page
  rows          jsonb not null default '[]'::jsonb,
  status        text not null default 'pending' check (status in ('pending', 'running', 'done', 'failed')),
  attempts      integer not null default 0,
  max_attempts  integer not null default 3,
  locked_by     text,
  locked_at     timestamptz,
  result        jsonb,
  last_error    text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create index pdf_link_requests_queue_idx on public.pdf_link_requests (created_at) where status = 'pending';
create index pdf_link_requests_building_idx on public.pdf_link_requests (building_id, created_at desc);
create trigger pdf_link_requests_updated_at before update on public.pdf_link_requests
  for each row execute function public.set_updated_at();

alter table public.pdf_link_requests enable row level security;
revoke all on public.pdf_link_requests from anon;
create policy pdf_link_requests_select on public.pdf_link_requests
  for select to authenticated using (public.is_building_owner(building_id));
create policy pdf_link_requests_insert on public.pdf_link_requests
  for insert to authenticated with check (public.can_write_building(building_id) and status = 'pending');

create or replace function public.claim_pdf_link_request(p_worker_id text, p_lease_seconds integer default 600)
returns setof public.pdf_link_requests
language plpgsql
security definer
set search_path = public
as $$
declare
  v_req public.pdf_link_requests;
begin
  update public.pdf_link_requests
     set status = case when attempts >= max_attempts then 'failed' else 'pending' end,
         last_error = 'Bail expiré (worker sans réponse)', locked_by = null, locked_at = null
   where status = 'running' and locked_at < now() - make_interval(secs => p_lease_seconds);

  select r.* into v_req
    from public.pdf_link_requests r
    join public.buildings b on b.id = r.building_id
   where r.status = 'pending' and not b.deleting
   order by r.created_at
   limit 1
   for update of r skip locked;
  if not found then
    return;
  end if;

  update public.pdf_link_requests
     set status = 'running', attempts = attempts + 1, locked_by = p_worker_id, locked_at = now()
   where id = v_req.id
  returning * into v_req;
  return next v_req;
end;
$$;

create or replace function public.finish_pdf_link_request(
  p_id uuid, p_worker_id text, p_ok boolean, p_result jsonb, p_result_path text, p_error text
)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
begin
  update public.pdf_link_requests
     set status = case when p_ok then 'done'
                       when attempts >= max_attempts then 'failed'
                       else 'pending' end,
         result = coalesce(p_result, result),
         result_path = coalesce(p_result_path, result_path),
         last_error = p_error,
         locked_by = null, locked_at = null
   where id = p_id and status = 'running' and locked_by = p_worker_id;
  return found;
end;
$$;

revoke all on function public.claim_pdf_link_request(text, integer) from public, anon, authenticated;
revoke all on function public.finish_pdf_link_request(uuid, text, boolean, jsonb, text, text) from public, anon, authenticated;
grant execute on function public.claim_pdf_link_request(text, integer) to service_role;
grant execute on function public.finish_pdf_link_request(uuid, text, boolean, jsonb, text, text) to service_role;

-- Les « begin_building_deletion » doivent aussi renvoyer ces fichiers
create or replace function public.begin_building_deletion(p_building_id uuid)
returns table (bucket_id text, object_path text)
language plpgsql
security definer
set search_path = public
as $$
declare
  v_building public.buildings;
begin
  select * into v_building from public.buildings where id = p_building_id for update;
  if not found then
    raise exception 'Bâtiment introuvable' using errcode = 'P0002';
  end if;
  if not public.is_service_role() and v_building.owner_id is distinct from auth.uid() then
    raise exception 'Accès refusé' using errcode = '42501';
  end if;

  update public.buildings set deleting = true where id = p_building_id;

  update public.job_tasks
     set status = 'cancelled', locked_by = null, locked_at = null, finished_at = now()
   where building_id = p_building_id and status in ('pending', 'running');
  update public.job_passes
     set status = 'cancelled', finished_at = now()
   where building_id = p_building_id and status in ('pending', 'running', 'partial_failed');
  update public.jobs
     set status = 'cancelled', finished_at = now(), last_error = 'Bâtiment en cours de suppression'
   where building_id = p_building_id and status in ('queued', 'running', 'needs_attention');
  update public.pdf_link_requests
     set status = 'failed', last_error = 'Bâtiment en cours de suppression', locked_by = null, locked_at = null
   where building_id = p_building_id and status in ('pending', 'running');

  return query
    select 'pdfs'::text, d.storage_path from public.documents d where d.building_id = p_building_id
    union all
    select 'croquis'::text, s.storage_path from public.sketches s where s.building_id = p_building_id
    union all
    select 'exports'::text, e.storage_path from public.exports e where e.building_id = p_building_id
    union all
    select 'exports'::text, r.source_path from public.pdf_link_requests r where r.building_id = p_building_id
    union all
    select 'exports'::text, r.result_path from public.pdf_link_requests r
     where r.building_id = p_building_id and r.result_path is not null;
end;
$$;
revoke all on function public.begin_building_deletion(uuid) from public, anon;
grant execute on function public.begin_building_deletion(uuid) to authenticated, service_role;
