-- Pièces visitées / non visitées lues dans la partie « éléments de repérage » du rapport
alter table public.rooms add column if not exists visited boolean not null default true;
alter table public.rooms add column if not exists visit_note text;
-- 'liste' : pièce ajoutée depuis la liste des locaux du rapport (remplacée à chaque nouvelle analyse)
alter table public.rooms add column if not exists survey text;
