-- =====================================================================
--  Migration 3/4 : buckets Storage privés + policies
--  Convention de chemins (1er segment = id du bâtiment) :
--    pdfs     : <building_id>/<document_id>.pdf
--    croquis  : <building_id>/<document_id>/p<page>-<n>.png
--    exports  : <building_id>/<export_id>.<ext>
--               _templates/<user_id>/<template_id>.<ext>   (modèles d'export)
-- =====================================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values
  ('pdfs',    'pdfs',    false, 209715200, array['application/pdf']),
  ('croquis', 'croquis', false, 52428800,  array['image/png', 'image/jpeg', 'image/webp']),
  ('exports', 'exports', false, 104857600, array[
     'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
     'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
     'application/pdf',
     'application/zip',
     'text/html'
  ])
on conflict (id) do update
  set public = excluded.public,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

-- Autorisation d'accès à un objet selon son chemin.
-- p_write = true : refuse si le bâtiment est en cours de suppression.
create or replace function public.storage_path_allowed(p_name text, p_write boolean)
returns boolean
language plpgsql
stable
security definer
set search_path = public
as $$
declare
  v_segments text[] := string_to_array(p_name, '/');
  v_building uuid;
begin
  if auth.uid() is null or v_segments is null or array_length(v_segments, 1) < 2 then
    return false;
  end if;

  if v_segments[1] = '_templates' then
    return v_segments[2] = auth.uid()::text;
  end if;

  v_building := public.try_uuid(v_segments[1]);
  if v_building is null then
    return false;
  end if;

  return exists (
    select 1 from public.buildings b
    where b.id = v_building
      and b.owner_id = auth.uid()
      and (not p_write or not b.deleting)
  );
end;
$$;

revoke all on function public.storage_path_allowed(text, boolean) from public;
grant execute on function public.storage_path_allowed(text, boolean) to authenticated;

create policy "amiante_read_own_objects" on storage.objects
  for select to authenticated
  using (bucket_id in ('pdfs', 'croquis', 'exports') and public.storage_path_allowed(name, false));

create policy "amiante_insert_own_objects" on storage.objects
  for insert to authenticated
  with check (bucket_id in ('pdfs', 'croquis', 'exports') and public.storage_path_allowed(name, true));

create policy "amiante_update_own_objects" on storage.objects
  for update to authenticated
  using (bucket_id in ('pdfs', 'croquis', 'exports') and public.storage_path_allowed(name, true))
  with check (bucket_id in ('pdfs', 'croquis', 'exports') and public.storage_path_allowed(name, true));

create policy "amiante_delete_own_objects" on storage.objects
  for delete to authenticated
  using (bucket_id in ('pdfs', 'croquis', 'exports') and public.storage_path_allowed(name, false));
