-- Mode de conclusion « Postérieur à 1997 » (matériau posé après l'interdiction de l'amiante),
-- distinct du jugement personnel et du document technique.
alter type public.conclusion_mode add value if not exists 'POSTERIEUR_1997';
