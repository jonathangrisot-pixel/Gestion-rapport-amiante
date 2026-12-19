-- =====================================================================
--  Migration 4/4 : pipeline asynchrone multi-passes
--
--  Cycle de vie :
--    enqueue_document_pipeline()  -> job + passes ; passe 0 (préparation) = 1 tâche
--    worker : claim_next_task() -> traite -> complete_task() / fail_task()
--    refresh_pass() : quand une passe n'a plus de tâche ouverte
--        - toutes OK      -> passe "done" -> advance_job() planifie la passe suivante
--        - au moins 1 KO  -> passe "partial_failed", job "needs_attention"
--    Utilisateur : retry_failed_tasks()  (bouton "Relancer les pages en échec")
--                  force_continue_job()  (continuer en journalisant les pages manquantes)
--                  cancel_job()
--    Baux : une tâche "running" dont le worker ne donne plus signe de vie
--           (locked_at trop ancien) est reprise automatiquement.
-- =====================================================================

-- ---------------------------------------------------------------------
--  Helpers internes
-- ---------------------------------------------------------------------
create or replace function public.is_service_role()
returns boolean
language sql
stable
as $$
  select coalesce(auth.jwt() ->> 'role', '') = 'service_role';
$$;

create or replace function public.pass_label(p_pass integer)
returns text
language sql
immutable
as $$
  select case p_pass
    when 0 then 'Préparation (comptage des pages, planification)'
    when 1 then 'Passe 1 — Extraction texte + OCR/vision'
    when 2 then 'Passe 2 — Recensement exhaustif'
    when 3 then 'Passe 3 — Audit croisé'
    else 'Passe ' || p_pass
  end;
$$;

create or replace function public.log_job_event(
  p_job_id uuid,
  p_task_id uuid,
  p_level text,
  p_message text,
  p_data jsonb default '{}'::jsonb
)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.job_events (job_id, building_id, task_id, level, message, data)
  select j.id, j.building_id, p_task_id, p_level, p_message, coalesce(p_data, '{}'::jsonb)
  from public.jobs j
  where j.id = p_job_id;
end;
$$;

-- Crée les tâches d'une passe par lots de pages. Retourne le nombre de tâches.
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
begin
  select * into v_pass from public.job_passes where id = p_pass_id;
  select * into v_job from public.jobs where id = v_pass.job_id;

  insert into public.job_tasks (job_id, job_pass_id, building_id, document_id, pass_number, page_from, page_to)
  select v_job.id, v_pass.id, v_job.building_id, v_job.document_id, v_pass.pass_number,
         s, least(s + p_batch_size - 1, p_page_count)
  from generate_series(1, greatest(p_page_count, 0), p_batch_size) as s;

  get diagnostics v_count = row_count;

  update public.job_passes
     set total_tasks = v_count, done_tasks = 0, failed_tasks = 0
   where id = p_pass_id;

  return v_count;
end;
$$;

-- Passe à la passe suivante (ou termine le job).
create or replace function public.advance_job(p_job_id uuid)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_job    public.jobs;
  v_next   public.job_passes;
  v_pages  integer;
  v_count  integer;
  v_errors boolean;
begin
  select * into v_job from public.jobs where id = p_job_id for update;
  if not found or v_job.status not in ('queued', 'running', 'needs_attention') then
    return;
  end if;

  select * into v_next
    from public.job_passes
   where job_id = p_job_id and status = 'pending'
   order by pass_number
   limit 1;

  if not found then
    select exists (
      select 1 from public.job_passes where job_id = p_job_id and status = 'done_with_errors'
    ) into v_errors;

    update public.jobs
       set status = 'done', current_pass = null, finished_at = now(), last_error = null
     where id = p_job_id;

    update public.documents
       set status = case when v_errors then 'needs_attention'::public.document_status
                         else 'processed'::public.document_status end
     where id = v_job.document_id;

    perform public.log_job_event(p_job_id, null, case when v_errors then 'warning' else 'info' end,
      case when v_errors
           then 'Traitement terminé avec des pages non traitées (voir le journal d''anomalies)'
           else 'Traitement terminé' end);
    return;
  end if;

  select page_count into v_pages from public.documents where id = v_job.document_id;
  if v_pages is null then
    update public.jobs
       set status = 'failed', finished_at = now(),
           last_error = 'Nombre de pages inconnu : la préparation n''a pas abouti'
     where id = p_job_id;
    update public.documents set status = 'error' where id = v_job.document_id;
    perform public.log_job_event(p_job_id, null, 'error', 'Nombre de pages inconnu : impossible de planifier ' || v_next.name);
    return;
  end if;

  update public.job_passes
     set status = 'running', started_at = now(), finished_at = null
   where id = v_next.id;

  update public.jobs
     set status = 'running', current_pass = v_next.pass_number, last_error = null
   where id = p_job_id;

  v_count := public.plan_pass_tasks(v_next.id, v_pages, v_job.batch_size);

  perform public.log_job_event(p_job_id, null, 'info',
    format('%s démarrée : %s lot(s) de %s page(s) max sur %s page(s)', v_next.name, v_count, v_job.batch_size, v_pages),
    jsonb_build_object('pass', v_next.pass_number, 'tasks', v_count, 'pages', v_pages));

  if v_count = 0 then
    perform public.refresh_pass(v_next.id);
  end if;
end;
$$;

-- Recalcule la progression d'une passe et déclenche la suite si elle est terminée.
create or replace function public.refresh_pass(p_pass_id uuid)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_pass   public.job_passes;
  v_total  integer;
  v_done   integer;
  v_failed integer;
  v_open   integer;
  v_doc    uuid;
begin
  select * into v_pass from public.job_passes where id = p_pass_id for update;
  if not found then
    return;
  end if;

  select count(*),
         count(*) filter (where status = 'done'),
         count(*) filter (where status = 'failed'),
         count(*) filter (where status in ('pending', 'running'))
    into v_total, v_done, v_failed, v_open
    from public.job_tasks
   where job_pass_id = p_pass_id;

  update public.job_passes
     set total_tasks = v_total, done_tasks = v_done, failed_tasks = v_failed
   where id = p_pass_id;

  if v_pass.status <> 'running' or v_open > 0 then
    return;
  end if;

  select document_id into v_doc from public.jobs where id = v_pass.job_id;

  if v_failed > 0 then
    update public.job_passes set status = 'partial_failed', finished_at = now() where id = p_pass_id;

    update public.jobs
       set status = 'needs_attention',
           last_error = format('%s lot(s) en échec — %s', v_failed, v_pass.name)
     where id = v_pass.job_id and status in ('queued', 'running');

    update public.documents set status = 'needs_attention' where id = v_doc;

    perform public.log_job_event(v_pass.job_id, null, 'error',
      format('%s : %s lot(s) en échec après toutes les tentatives. Utilisez « Relancer les pages en échec ».', v_pass.name, v_failed),
      jsonb_build_object('pass', v_pass.pass_number, 'failed', v_failed));
  else
    update public.job_passes set status = 'done', finished_at = now() where id = p_pass_id;
    perform public.log_job_event(v_pass.job_id, null, 'info', format('%s terminée (%s lot(s))', v_pass.name, v_done),
      jsonb_build_object('pass', v_pass.pass_number));
    perform public.advance_job(v_pass.job_id);
  end if;
end;
$$;

-- ---------------------------------------------------------------------
--  API utilisateur
-- ---------------------------------------------------------------------
create or replace function public.enqueue_document_pipeline(
  p_document_id uuid,
  p_passes integer[] default array[0, 1],
  p_batch_size integer default 10
)
returns uuid
language plpgsql
security definer
set search_path = public
as $$
declare
  v_doc    public.documents;
  v_passes integer[];
  v_job_id uuid;
  v_pass   integer;
  v_pass0  uuid;
begin
  select * into v_doc from public.documents where id = p_document_id;
  if not found then
    raise exception 'Document introuvable' using errcode = 'P0002';
  end if;

  if not public.is_service_role() and not public.can_write_building(v_doc.building_id) then
    raise exception 'Accès refusé à ce document' using errcode = '42501';
  end if;

  if p_batch_size is null or p_batch_size < 1 or p_batch_size > 200 then
    raise exception 'Taille de lot invalide (1 à 200 pages)' using errcode = '22023';
  end if;

  select array_agg(distinct p order by p)
    into v_passes
    from unnest(coalesce(p_passes, array[]::integer[]) || array[0]) as p;

  if exists (select 1 from unnest(v_passes) p where p < 0 or p > 3) then
    raise exception 'Passes autorisées : 0 à 3' using errcode = '22023';
  end if;

  if exists (
    select 1 from public.jobs
     where document_id = p_document_id and status in ('queued', 'running', 'needs_attention')
  ) then
    raise exception 'Un traitement est déjà actif pour ce document' using errcode = '23505';
  end if;

  insert into public.jobs (building_id, document_id, status, passes, current_pass, batch_size)
  values (v_doc.building_id, p_document_id, 'queued', v_passes, 0, p_batch_size)
  returning id into v_job_id;

  foreach v_pass in array v_passes loop
    insert into public.job_passes (job_id, building_id, pass_number, name, status, started_at)
    values (v_job_id, v_doc.building_id, v_pass, public.pass_label(v_pass),
            case when v_pass = 0 then 'running'::public.pass_status else 'pending'::public.pass_status end,
            case when v_pass = 0 then now() end)
    returning case when v_pass = 0 then id end into v_pass0;

    if v_pass = 0 then
      insert into public.job_tasks (job_id, job_pass_id, building_id, document_id, pass_number, page_from, page_to)
      values (v_job_id, v_pass0, v_doc.building_id, p_document_id, 0, null, null);
      update public.job_passes set total_tasks = 1 where id = v_pass0;
    end if;
  end loop;

  update public.documents set status = 'processing' where id = p_document_id;

  perform public.log_job_event(v_job_id, null, 'info',
    format('Traitement mis en file : passes %s, lots de %s pages', array_to_string(v_passes, ', '), p_batch_size),
    jsonb_build_object('passes', v_passes, 'batch_size', p_batch_size));

  return v_job_id;
end;
$$;

-- Bouton "Relancer les pages en échec"
create or replace function public.retry_failed_tasks(p_job_id uuid)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  v_job   public.jobs;
  v_count integer;
  r       record;
begin
  select * into v_job from public.jobs where id = p_job_id for update;
  if not found then
    raise exception 'Traitement introuvable' using errcode = 'P0002';
  end if;
  if not public.is_service_role() and not public.can_write_building(v_job.building_id) then
    raise exception 'Accès refusé' using errcode = '42501';
  end if;
  if v_job.status not in ('needs_attention', 'running') then
    raise exception 'Ce traitement ne peut pas être relancé (statut : %)', v_job.status using errcode = '22023';
  end if;

  update public.job_tasks
     set status = 'pending', attempts = 0, available_at = now(),
         locked_by = null, locked_at = null, finished_at = null
   where job_id = p_job_id and status = 'failed';
  get diagnostics v_count = row_count;

  if v_count = 0 then
    return 0;
  end if;

  update public.job_passes
     set status = 'running', finished_at = null
   where job_id = p_job_id and status = 'partial_failed';

  update public.jobs
     set status = 'running', last_error = null, finished_at = null
   where id = p_job_id;

  update public.documents set status = 'processing' where id = v_job.document_id;

  for r in select id from public.job_passes where job_id = p_job_id and status = 'running' loop
    perform public.refresh_pass(r.id);
  end loop;

  perform public.log_job_event(p_job_id, null, 'info',
    format('Relance manuelle de %s lot(s) en échec', v_count), jsonb_build_object('tasks', v_count));

  return v_count;
end;
$$;

-- Continuer malgré des lots en échec : chaque lot manquant est journalisé en anomalie critique.
create or replace function public.force_continue_job(p_job_id uuid)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare
  v_job   public.jobs;
  v_pass  public.job_passes;
  v_count integer := 0;
  t       record;
begin
  select * into v_job from public.jobs where id = p_job_id for update;
  if not found then
    raise exception 'Traitement introuvable' using errcode = 'P0002';
  end if;
  if not public.is_service_role() and not public.can_write_building(v_job.building_id) then
    raise exception 'Accès refusé' using errcode = '42501';
  end if;
  if v_job.status <> 'needs_attention' then
    raise exception 'Seul un traitement « à vérifier » peut être poursuivi' using errcode = '22023';
  end if;

  select * into v_pass
    from public.job_passes
   where job_id = p_job_id and status = 'partial_failed'
   order by pass_number
   limit 1
   for update;
  if not found then
    raise exception 'Aucune passe en échec à poursuivre' using errcode = '22023';
  end if;
  if v_pass.pass_number = 0 then
    raise exception 'La préparation (comptage des pages) doit réussir : relancez-la' using errcode = '22023';
  end if;

  for t in
    select * from public.job_tasks
     where job_pass_id = v_pass.id and status = 'failed'
     order by page_from
  loop
    insert into public.anomalies (building_id, document_id, job_id, pass_number, page_number, category, severity, reason, excerpt)
    values (v_job.building_id, v_job.document_id, p_job_id, v_pass.pass_number, t.page_from,
            'pages_non_traitees', 'critical',
            format('Pages %s à %s non traitées (%s) après %s tentative(s). Contrôle manuel obligatoire.',
                   t.page_from, t.page_to, v_pass.name, t.attempts),
            left(coalesce(t.last_error, 'Erreur non précisée'), 1000));
    v_count := v_count + 1;
  end loop;

  update public.job_passes set status = 'done_with_errors', finished_at = now() where id = v_pass.id;
  update public.jobs set status = 'running', last_error = null where id = p_job_id;
  update public.documents set status = 'processing' where id = v_job.document_id;

  perform public.log_job_event(p_job_id, null, 'warning',
    format('Poursuite forcée après %s : %s lot(s) journalisé(s) en anomalie critique', v_pass.name, v_count));

  perform public.advance_job(p_job_id);
  return v_count;
end;
$$;

create or replace function public.cancel_job(p_job_id uuid)
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_job public.jobs;
begin
  select * into v_job from public.jobs where id = p_job_id for update;
  if not found then
    raise exception 'Traitement introuvable' using errcode = 'P0002';
  end if;
  if not public.is_service_role() and not public.is_building_owner(v_job.building_id) then
    raise exception 'Accès refusé' using errcode = '42501';
  end if;
  if v_job.status in ('done', 'cancelled', 'failed') then
    return;
  end if;

  update public.job_tasks
     set status = 'cancelled', locked_by = null, locked_at = null, finished_at = now()
   where job_id = p_job_id and status in ('pending', 'running');
  update public.job_passes
     set status = 'cancelled', finished_at = now()
   where job_id = p_job_id and status in ('pending', 'running', 'partial_failed');
  update public.jobs
     set status = 'cancelled', finished_at = now(), last_error = 'Annulé par l''utilisateur'
   where id = p_job_id;
  update public.documents set status = 'cancelled' where id = v_job.document_id and status <> 'processed';

  perform public.log_job_event(p_job_id, null, 'warning', 'Traitement annulé');
end;
$$;

-- Début de suppression définitive : verrouille le bâtiment, annule les jobs
-- et retourne les objets Storage connus. La route serveur supprime ensuite
-- les objets (liste connue + parcours récursif des préfixes) puis la ligne.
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

  return query
    select 'pdfs'::text, d.storage_path from public.documents d where d.building_id = p_building_id
    union all
    select 'croquis'::text, s.storage_path from public.sketches s where s.building_id = p_building_id
    union all
    select 'exports'::text, e.storage_path from public.exports e where e.building_id = p_building_id;
end;
$$;

-- ---------------------------------------------------------------------
--  API worker (service_role uniquement)
-- ---------------------------------------------------------------------
create or replace function public.claim_next_task(p_worker_id text, p_lease_seconds integer default 600)
returns setof public.job_tasks
language plpgsql
security definer
set search_path = public
as $$
declare
  v_task public.job_tasks;
  r      record;
begin
  -- 1) Reprise des baux expirés (worker arrêté, crash, redéploiement...)
  for r in
    select t.id, t.job_id, t.job_pass_id, t.attempts, t.max_attempts, t.locked_by
      from public.job_tasks t
     where t.status = 'running'
       and t.locked_at < now() - make_interval(secs => p_lease_seconds)
     for update skip locked
  loop
    if r.attempts >= r.max_attempts then
      update public.job_tasks
         set status = 'failed', locked_by = null, locked_at = null, finished_at = now(),
             last_error = format('Bail expiré (worker %s sans réponse) après %s tentative(s)', r.locked_by, r.attempts)
       where id = r.id;
    else
      update public.job_tasks
         set status = 'pending', locked_by = null, locked_at = null, available_at = now(),
             last_error = format('Bail expiré (worker %s sans réponse) : reprise automatique', r.locked_by)
       where id = r.id;
    end if;
    perform public.log_job_event(r.job_id, r.id, 'warning', 'Tâche reprise après expiration du bail');
    perform public.refresh_pass(r.job_pass_id);
  end loop;

  -- 2) Prise de la prochaine tâche disponible (FIFO par job, puis par passe et par page)
  select t.* into v_task
    from public.job_tasks t
    join public.jobs j on j.id = t.job_id
    join public.job_passes p on p.id = t.job_pass_id
    join public.buildings b on b.id = t.building_id
   where t.status = 'pending'
     and t.available_at <= now()
     and j.status in ('queued', 'running')
     and p.status = 'running'
     and not b.deleting
   order by j.created_at, t.pass_number, t.page_from nulls first, t.created_at
   limit 1
   for update of t skip locked;

  if not found then
    return;
  end if;

  update public.job_tasks
     set status = 'running', attempts = attempts + 1, locked_by = p_worker_id, locked_at = now()
   where id = v_task.id
  returning * into v_task;

  update public.jobs
     set status = 'running', started_at = coalesce(started_at, now())
   where id = v_task.job_id and status = 'queued';

  return next v_task;
end;
$$;

create or replace function public.heartbeat_task(p_task_id uuid, p_worker_id text)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
begin
  update public.job_tasks
     set locked_at = now()
   where id = p_task_id and status = 'running' and locked_by = p_worker_id;
  return found;
end;
$$;

create or replace function public.complete_task(p_task_id uuid, p_worker_id text, p_result jsonb default '{}'::jsonb)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  v_pass_id uuid;
begin
  update public.job_tasks
     set status = 'done', result = coalesce(p_result, '{}'::jsonb), finished_at = now(),
         locked_by = null, locked_at = null
   where id = p_task_id and status = 'running' and locked_by = p_worker_id
  returning job_pass_id into v_pass_id;

  if v_pass_id is null then
    return false;   -- tâche annulée ou reprise par un autre worker : résultat ignoré
  end if;

  perform public.refresh_pass(v_pass_id);
  return true;
end;
$$;

create or replace function public.fail_task(
  p_task_id uuid,
  p_worker_id text,
  p_error text,
  p_retryable boolean default true
)
returns text
language plpgsql
security definer
set search_path = public
as $$
declare
  v_task   public.job_tasks;
  v_status public.task_status;
begin
  select * into v_task from public.job_tasks
   where id = p_task_id and status = 'running' and locked_by = p_worker_id
   for update;
  if not found then
    return null;
  end if;

  if p_retryable and v_task.attempts < v_task.max_attempts then
    v_status := 'pending';
    update public.job_tasks
       set status = 'pending', locked_by = null, locked_at = null,
           last_error = left(p_error, 4000),
           -- backoff exponentiel : 15 s, 30 s, 60 s... plafonné à 10 min
           available_at = now() + make_interval(secs => least(600, 15 * power(2, v_task.attempts - 1)))
     where id = p_task_id;
  else
    v_status := 'failed';
    update public.job_tasks
       set status = 'failed', locked_by = null, locked_at = null, finished_at = now(),
           last_error = left(p_error, 4000)
     where id = p_task_id;
  end if;

  perform public.log_job_event(v_task.job_id, p_task_id,
    case when v_status = 'failed' then 'error' else 'warning' end,
    format('Lot pages %s-%s (passe %s), tentative %s/%s : %s',
           coalesce(v_task.page_from::text, '-'), coalesce(v_task.page_to::text, '-'),
           v_task.pass_number, v_task.attempts, v_task.max_attempts, left(p_error, 500)));

  perform public.refresh_pass(v_task.job_pass_id);
  return v_status::text;
end;
$$;

-- ---------------------------------------------------------------------
--  Droits d'exécution
-- ---------------------------------------------------------------------
revoke all on function public.is_service_role() from public, anon;
revoke all on function public.pass_label(integer) from public, anon;
revoke all on function public.log_job_event(uuid, uuid, text, text, jsonb) from public, anon, authenticated;
revoke all on function public.plan_pass_tasks(uuid, integer, integer) from public, anon, authenticated;
revoke all on function public.advance_job(uuid) from public, anon, authenticated;
revoke all on function public.refresh_pass(uuid) from public, anon, authenticated;
revoke all on function public.enqueue_document_pipeline(uuid, integer[], integer) from public, anon;
revoke all on function public.retry_failed_tasks(uuid) from public, anon;
revoke all on function public.force_continue_job(uuid) from public, anon;
revoke all on function public.cancel_job(uuid) from public, anon;
revoke all on function public.begin_building_deletion(uuid) from public, anon;
revoke all on function public.claim_next_task(text, integer) from public, anon, authenticated;
revoke all on function public.heartbeat_task(uuid, text) from public, anon, authenticated;
revoke all on function public.complete_task(uuid, text, jsonb) from public, anon, authenticated;
revoke all on function public.fail_task(uuid, text, text, boolean) from public, anon, authenticated;

grant execute on function public.is_service_role() to authenticated, service_role;
grant execute on function public.pass_label(integer) to authenticated, service_role;
grant execute on function public.enqueue_document_pipeline(uuid, integer[], integer) to authenticated, service_role;
grant execute on function public.retry_failed_tasks(uuid) to authenticated, service_role;
grant execute on function public.force_continue_job(uuid) to authenticated, service_role;
grant execute on function public.cancel_job(uuid) to authenticated, service_role;
grant execute on function public.begin_building_deletion(uuid) to authenticated, service_role;
grant execute on function public.claim_next_task(text, integer) to service_role;
grant execute on function public.heartbeat_task(uuid, text) to service_role;
grant execute on function public.complete_task(uuid, text, jsonb) to service_role;
grant execute on function public.fail_task(uuid, text, text, boolean) to service_role;
