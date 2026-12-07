-- Soporte para CoDi Push (POST /codi/pn) y módulo La Libretita (Fiado Digital).
-- Conserva aislamiento por comercio, RLS estricto y permisos mínimos para puntocero_backend.
begin;

create table public.credit_tabs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users (id) on delete restrict,
    customer_name text not null check (char_length(btrim(customer_name)) between 1 and 60),
    phone text not null check (phone ~ '^[0-9]{10}$'),
    concept text not null default 'Fiado PuntoCero' check (char_length(btrim(concept)) between 1 and 40),
    amount_cents integer not null check (amount_cents between 100 and 99999999),
    status text not null default 'OPEN' check (status in ('OPEN', 'PAID', 'CANCELED')),
    last_charge_id text references public.transactions (id),
    created_at double precision not null,
    paid_at double precision,
    is_mock boolean not null default false
);

create index ix_credit_tabs_owner_mode_status
    on public.credit_tabs (user_id, is_mock, status, created_at desc);

alter table public.credit_tabs enable row level security;
revoke all on table public.credit_tabs from public, anon, authenticated, service_role;
grant select, insert on table public.credit_tabs to puntocero_backend;
grant update (status, last_charge_id, paid_at) on table public.credit_tabs to puntocero_backend;

create policy credit_tabs_backend_read on public.credit_tabs
    for select to puntocero_backend using (true);
create policy credit_tabs_backend_create on public.credit_tabs
    for insert to puntocero_backend with check (true);
create policy credit_tabs_backend_update on public.credit_tabs
    for update to puntocero_backend using (true) with check (true);

alter table public.transactions
    drop constraint transactions_payment_method_check,
    add constraint transactions_payment_method_check check (payment_method in ('CASH', 'CODI', 'CODI_PUSH')),
    add column customer_phone_last4 text check (customer_phone_last4 ~ '^[0-9]{4}$'),
    add column credit_tab_id uuid references public.credit_tabs (id);

create index ix_transactions_credit_tab_id
    on public.transactions (credit_tab_id)
    where credit_tab_id is not null;

commit;
