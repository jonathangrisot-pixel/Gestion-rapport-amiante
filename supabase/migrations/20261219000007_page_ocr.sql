-- =====================================================================
--  OCR gratuit fait dans le navigateur (Tesseract.js)
--  Le texte des pages scannées est lu sur le poste de l'utilisateur
--  (le PDF ne quitte pas Supabase) puis réutilisé par la passe 1.
-- =====================================================================

create table public.page_ocr (
  id           uuid primary key default gen_random_uuid(),
  document_id  uuid not null references public.documents (id) on delete cascade,
  building_id  uuid not null references public.buildings (id) on delete cascade,
  page_number  integer not null check (page_number >= 1),
  text         text not null default '',
  confidence   numeric(5, 2) check (confidence is null or (confidence >= 0 and confidence <= 100)),
  engine       text not null default 'tesseract.js',
  created_by   uuid default auth.uid(),
  created_at   timestamptz not null default now(),
  unique (document_id, page_number)
);
create index page_ocr_building_idx on public.page_ocr (building_id);

alter table public.page_ocr enable row level security;

create policy page_ocr_select on public.page_ocr
  for select to authenticated using (public.is_building_owner(building_id));
create policy page_ocr_insert on public.page_ocr
  for insert to authenticated with check (public.can_write_building(building_id));
create policy page_ocr_update on public.page_ocr
  for update to authenticated
  using (public.can_write_building(building_id))
  with check (public.can_write_building(building_id));

grant select, insert, update on public.page_ocr to authenticated;
grant all on public.page_ocr to service_role;
