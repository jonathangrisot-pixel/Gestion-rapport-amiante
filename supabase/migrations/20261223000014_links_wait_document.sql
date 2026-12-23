-- Liens « œil » sans import préalable : la demande attend que le PDF déposé soit entièrement lu
-- (traitement terminé et pages scannées lues) avant d'être prise par le traitement des liens.

create or replace function public.document_ready_for_links(p_document_id uuid)
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  with last_job as (
    select j.id, j.status
      from public.jobs j
     where j.document_id = p_document_id
     order by j.created_at desc
     limit 1
  )
  select
    -- Document supprimé ou abandonné : on ne bloque pas la demande, elle échouera avec un message clair
    not exists (select 1 from public.documents d where d.id = p_document_id)
    or exists (select 1 from public.documents d where d.id = p_document_id and d.status in ('error', 'cancelled'))
    or (
      exists (select 1 from last_job where status = 'done')
      and not exists (select 1 from public.jobs j where j.document_id = p_document_id
                       and j.status in ('queued', 'running', 'needs_attention'))
      -- Analyse en attente des pages scannées (passes 2-3 pas encore faites)
      and not exists (select 1 from public.job_passes p join last_job l on l.id = p.job_id
                       where p.pass_number >= 2 and p.status = 'pending')
      -- Pages scannées pas encore lues dans le navigateur
      and not exists (select 1 from public.document_pages dp
                       where dp.document_id = p_document_id and dp.needs_vision
                         and dp.vision_text is null and dp.ocr_text is null
                         and not exists (select 1 from public.page_ocr o
                                          where o.document_id = dp.document_id and o.page_number = dp.page_number))
    );
$$;
revoke all on function public.document_ready_for_links(uuid) from public, anon;
grant execute on function public.document_ready_for_links(uuid) to authenticated, service_role;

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
     and (r.rows->>'wait_document_id' is null
          or public.document_ready_for_links((r.rows->>'wait_document_id')::uuid))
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
revoke all on function public.claim_pdf_link_request(text, integer) from public, anon, authenticated;
grant execute on function public.claim_pdf_link_request(text, integer) to service_role;
