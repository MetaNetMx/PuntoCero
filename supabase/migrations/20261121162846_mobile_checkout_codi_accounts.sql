begin;

create table public.bank_accounts (
    user_id uuid not null references auth.users (id) on delete restrict,
    is_mock boolean not null,
    holder_name text not null check (char_length(btrim(holder_name)) between 1 and 120),
    clabe_last4 text not null check (clabe_last4 ~ '^[0-9]{4}$'),
    status text not null check (status in ('REGISTERING', 'PENDING', 'PROCESSING', 'ACTIVE', 'ERROR')),
    consented_at double precision not null,
    updated_at double precision not null,
    pey_bank_account_id text unique check (char_length(pey_bank_account_id) between 1 and 128),
    primary key (user_id, is_mock),
    check (not is_mock or pey_bank_account_id is null),
    check (is_mock or status not in ('ACTIVE', 'PENDING', 'PROCESSING') or pey_bank_account_id is not null)
);

alter table public.bank_accounts enable row level security;
revoke all on table public.bank_accounts from public, anon, authenticated, service_role;
grant select, insert on table public.bank_accounts to puntocero_backend;
grant update (holder_name, clabe_last4, status, consented_at, updated_at, pey_bank_account_id)
    on table public.bank_accounts to puntocero_backend;

-- La API filtra por el id de la sesión. Los avisos firmados de Pey se
-- resuelven por el identificador de la cuenta y nunca por un usuario del cliente.
create policy bank_accounts_backend_read on public.bank_accounts for select to puntocero_backend using (true);
create policy bank_accounts_backend_create on public.bank_accounts for insert to puntocero_backend with check (true);
create policy bank_accounts_backend_update on public.bank_accounts for update to puntocero_backend
    using (true) with check (true);

alter table public.transactions
    add column payment_method text not null default 'CODI' check (payment_method in ('CASH', 'CODI')),
    add column request_id uuid,
    add column pey_bank_account_id text check (char_length(pey_bank_account_id) between 1 and 128),
    add constraint uq_transactions_owner_request unique (user_id, request_id),
    add constraint transactions_cash_must_be_recorded check (
        payment_method <> 'CASH' or (
            status = 'COMPLETED' and completed_at is not null and not is_mock and request_id is not null
            and qr_data is null and pey_qr_id is null and pey_bank_account_id is null
            and commission_saved_cents = 0
        )
    );

grant select (payment_method) on table public.transactions to authenticated;

commit;
