-- Empreinte visuelle d'un croquis : un même plan repris dans plusieurs rapports n'est gardé qu'une fois
alter table public.sketches add column if not exists image_hash text;
create index if not exists sketches_hash_idx on public.sketches (building_id, image_hash);
