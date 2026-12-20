-- Lecture côté serveur : pg_cron appelle /api/pipeline_tick chaque minute tant qu'il reste du travail,
-- sans navigateur ouvert. Le secret partagé est tiré au hasard ici et ne quitte jamais la base :
-- seule la fonction Vercel (clé service) peut le lire pour comparer l'en-tête reçu.
create extension if not exists pg_cron;
create extension if not exists pg_net;

create table if not exists public.pipeline_cron_secret (
  id boolean primary key default true check (id),
  secret text not null default encode(extensions.gen_random_bytes(32), 'hex')
);
alter table public.pipeline_cron_secret enable row level security;
revoke all on public.pipeline_cron_secret from public, anon, authenticated;
insert into public.pipeline_cron_secret (id) values (true) on conflict (id) do nothing;

create or replace function public.pipeline_cron_kick()
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_secret text;
  v_pending integer;
  i integer;
begin
  select count(*) into v_pending from public.job_tasks where status in ('pending', 'running');
  if v_pending = 0 and not exists (select 1 from public.pdf_link_requests where status = 'pending') then
    return;
  end if;
  select secret into v_secret from public.pipeline_cron_secret where id;
  -- deux lecteurs en parallèle (chaque appel travaille jusqu'à 150 s, la prise des tâches est atomique)
  for i in 1..2 loop
    perform net.http_post(
      url := 'https://gestion-rapport-amiante.vercel.app/api/pipeline_tick',
      headers := jsonb_build_object('Content-Type', 'application/json', 'X-Pipeline-Cron', v_secret),
      body := '{}'::jsonb,
      timeout_milliseconds := 300000
    );
  end loop;
end;
$$;
revoke all on function public.pipeline_cron_kick() from public, anon, authenticated;

select cron.unschedule(jobid) from cron.job where jobname = 'pipeline-tick';
select cron.schedule('pipeline-tick', '* * * * *', 'select public.pipeline_cron_kick()');
