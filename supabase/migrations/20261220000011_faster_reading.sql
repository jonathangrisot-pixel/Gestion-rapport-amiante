-- =====================================================================
--  Lecture plus rapide, mêmes résultats
--  1) Zones « tableau » de l'analyse de mise en page gardées en passe 1, réutilisées en passe 2
--  2) Plusieurs lecteurs en parallèle : passes 0-1 en parallèle, passes 2-3 dans l'ordre par bâtiment
--  3) Rapport avec pages scannées : arrêt avant le recensement tant que l'OCR n'a pas lu les scans
--     (évite une première analyse complète sans le texte des scans, refaite ensuite)
-- =====================================================================

alter table public.document_pages add column if not exists layout_tables jsonb;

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

  -- Pages scannées pas encore lues par l'OCR de l'appli : on s'arrête avant le recensement.
  -- L'OCR (navigateur) relance ensuite l'analyse complète une seule fois, avec le texte des scans.
  if v_next.pass_number >= 2 and exists (
    select 1 from public.document_pages dp
     where dp.document_id = v_job.document_id
       and dp.needs_vision
       and dp.vision_text is null
       and dp.ocr_text is null
       and not exists (select 1 from public.page_ocr o
                        where o.document_id = dp.document_id and o.page_number = dp.page_number)
  ) then
    update public.jobs
       set status = 'done', current_pass = null, finished_at = now(), last_error = null
     where id = p_job_id;
    -- Le document reste « en cours » jusqu'à l'analyse avec le texte des scans.
    perform public.log_job_event(p_job_id, null, 'info',
      'Pages scannées détectées : lecture OCR dans l''appli d''abord, puis analyse complète (une seule fois)',
      jsonb_build_object('waiting_ocr', true));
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
     -- Lecture en parallèle : préparation et extraction (passes 0-1) de tous les rapports en même temps.
     -- Recensement et audit (passes 2-3) gardent l'ordre d'import par bâtiment, comme avant : l'audit
     -- compare les rapports du bâtiment entre eux et doit voir exactement les mêmes données.
     and (t.pass_number < 2 or not exists (
           select 1 from public.jobs j2
            where j2.building_id = t.building_id
              and j2.id <> j.id
              and j2.status in ('queued', 'running')
              and j2.created_at < j.created_at))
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
