-- =====================================================================
--  Migration 6 : propagation des corrections de métadonnées d'un rapport
--  vers ses matériaux (uniquement les valeurs héritées, jamais une valeur
--  propre à la ligne).
-- =====================================================================

create or replace function public.propagate_document_metadata()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  if new.report_date is distinct from old.report_date then
    update public.materials
       set report_date = new.report_date
     where document_id = new.id
       and report_date is not distinct from old.report_date;
  end if;

  if new.report_type is distinct from old.report_type then
    update public.materials
       set report_type = new.report_type
     where document_id = new.id
       and report_type = old.report_type;
  end if;

  if new.dossier_number is distinct from old.dossier_number then
    update public.materials
       set dossier_number = new.dossier_number
     where document_id = new.id
       and dossier_number is not distinct from old.dossier_number;
  end if;

  return new;
end;
$$;

create trigger documents_propagate_metadata
  after update of report_date, report_type, dossier_number on public.documents
  for each row execute function public.propagate_document_metadata();

revoke all on function public.propagate_document_metadata() from public, anon, authenticated;
