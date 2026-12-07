-- Avisos firmados de Pey que no se pudieron conciliar con un cobro o una cuenta.
-- Antes se respondían con 409 y no quedaba rastro: si Pey dejaba de reintentar, un pago
-- recibido en el banco del comercio nunca aparecía en su corte. Aquí queda la evidencia
-- mínima para conciliar a mano. No guarda datos personales ni la CLABE.
begin;

create table public.pey_webhook_rejections (
    webhook_id text primary key check (char_length(webhook_id) between 1 and 256),
    event_type text not null check (char_length(event_type) between 1 and 64),
    reason text not null check (char_length(reason) between 1 and 200),
    codi_qr_id text check (char_length(codi_qr_id) between 1 and 128),
    transaction_id text check (char_length(transaction_id) between 1 and 128),
    bank_account_id text check (char_length(bank_account_id) between 1 and 128),
    amount_cents integer check (amount_cents between 100 and 99999999),
    received_at double precision not null
);

alter table public.pey_webhook_rejections enable row level security;
revoke all on table public.pey_webhook_rejections from public, anon, authenticated, service_role;
grant select, insert on table public.pey_webhook_rejections to puntocero_backend;

create policy pey_webhook_rejections_backend_read on public.pey_webhook_rejections
    for select to puntocero_backend using (true);
create policy pey_webhook_rejections_backend_create on public.pey_webhook_rejections
    for insert to puntocero_backend with check (true);

commit;
