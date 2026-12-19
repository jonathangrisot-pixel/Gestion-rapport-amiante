-- Type de fibre d'amiante lu sur le bulletin d'analyse (« Variété d'amiante : Chrysotile »)
alter table public.materials add column if not exists fiber_type text;
comment on column public.materials.fiber_type is
  'Variété(s) d''amiante lue(s) sur le bulletin d''analyse rattaché (null = non précisé, jamais déduit)';
