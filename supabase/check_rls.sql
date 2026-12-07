-- Ejecutar como postgres después de aplicar la migración. Sólo usa usuarios ficticios
-- y referencias explícitas para que ROLLBACK tampoco avance la secuencia de cobros.
begin;

select set_config('puntocero.test.user_a', gen_random_uuid()::text, true),
       set_config('puntocero.test.user_b', gen_random_uuid()::text, true);

insert into auth.users (id, aud, role, raw_user_meta_data) values
    (current_setting('puntocero.test.user_a')::uuid, 'authenticated', 'authenticated', '{"name":"Tienda Alfa"}'),
    (current_setting('puntocero.test.user_b')::uuid, 'authenticated', 'authenticated', '{"name":"Tienda Beta"}');

insert into public.transactions (reference, id, public_token, user_id, amount_cents, concept, created_at, is_mock) values
    (9999998, replace(gen_random_uuid()::text, '-', ''), replace(gen_random_uuid()::text, '-', ''),
     current_setting('puntocero.test.user_a')::uuid, 1000, 'Compra Alfa', extract(epoch from now()), true),
    (9999999, replace(gen_random_uuid()::text, '-', ''), replace(gen_random_uuid()::text, '-', ''),
     current_setting('puntocero.test.user_b')::uuid, 2000, 'Compra Beta', extract(epoch from now()), true);

insert into public.bank_accounts (user_id, is_mock, holder_name, clabe_last4, status, consented_at, updated_at)
values (current_setting('puntocero.test.user_a')::uuid, true, 'Titular Alfa', '1234', 'ACTIVE',
        extract(epoch from now()), extract(epoch from now()));

set local role authenticated;

do $$
declare
    owner_id uuid;
    expected_name text;
begin
    foreach owner_id in array array[
        current_setting('puntocero.test.user_a')::uuid,
        current_setting('puntocero.test.user_b')::uuid
    ] loop
        perform set_config('request.jwt.claim.sub', owner_id::text, true);
        perform set_config('request.jwt.claims', jsonb_build_object('sub', owner_id, 'role', 'authenticated')::text, true);
        expected_name := case when owner_id = current_setting('puntocero.test.user_a')::uuid then 'Tienda Alfa' else 'Tienda Beta' end;

        if (select count(id) from public.profiles) <> 1
           or (select display_name from public.profiles where id = owner_id) is distinct from expected_name then
            raise exception 'El perfil propio no se creó o RLS permitió leer un perfil ajeno';
        end if;
        if (select count(id) from public.transactions) <> 1
           or not exists (select id from public.transactions where user_id = owner_id) then
            raise exception 'RLS no aisló los cobros por comercio';
        end if;
    end loop;

    if has_any_column_privilege('public.transactions', 'INSERT')
       or has_any_column_privilege('public.transactions', 'UPDATE')
       or has_table_privilege('public.transactions', 'DELETE')
       or has_column_privilege('public.transactions', 'public_token', 'SELECT')
       or has_column_privilege('public.transactions', 'qr_data', 'SELECT')
       or has_column_privilege('public.transactions', 'pey_bank_account_id', 'SELECT')
       or has_column_privilege('public.transactions', 'request_id', 'SELECT')
       or has_any_column_privilege('public.pey_payments', 'SELECT')
       or has_any_column_privilege('public.bank_accounts', 'SELECT')
       or has_any_column_privilege('public.bank_accounts', 'INSERT')
       or has_any_column_privilege('public.pey_webhook_rejections', 'SELECT')
       or has_any_column_privilege('public.credit_tabs', 'SELECT')
       or has_any_column_privilege('public.credit_tabs', 'INSERT')
       or has_column_privilege('public.transactions', 'customer_phone_last4', 'SELECT')
       or has_column_privilege('public.transactions', 'credit_tab_id', 'SELECT') then
        raise exception 'El rol authenticated tiene permisos innecesarios';
    end if;
end;
$$;

reset role;
set local role anon;

do $$
begin
    if has_any_column_privilege('public.profiles', 'SELECT')
       or has_any_column_privilege('public.transactions', 'SELECT')
       or has_any_column_privilege('public.pey_payments', 'SELECT')
       or has_any_column_privilege('public.bank_accounts', 'SELECT')
       or has_any_column_privilege('public.pey_webhook_rejections', 'SELECT')
       or has_any_column_privilege('public.credit_tabs', 'SELECT') then
        raise exception 'El rol anon obtuvo acceso a datos del mostrador';
    end if;
end;
$$;

reset role;

do $$
begin
    if exists (select from pg_roles where rolname = 'puntocero_backend' and (rolsuper or rolbypassrls))
       or not has_sequence_privilege('puntocero_backend', 'public.transactions_reference_seq', 'USAGE')
       or not has_table_privilege('puntocero_backend', 'public.transactions', 'SELECT')
       or not has_column_privilege('puntocero_backend', 'public.transactions', 'status', 'UPDATE')
       or has_column_privilege('puntocero_backend', 'public.transactions', 'user_id', 'UPDATE')
       or not has_table_privilege('puntocero_backend', 'public.pey_payments', 'INSERT')
       or has_table_privilege('puntocero_backend', 'public.pey_payments', 'DELETE')
       or not has_table_privilege('puntocero_backend', 'public.bank_accounts', 'SELECT')
       or not has_column_privilege('puntocero_backend', 'public.bank_accounts', 'status', 'UPDATE')
       or has_column_privilege('puntocero_backend', 'public.bank_accounts', 'user_id', 'UPDATE')
       or not has_table_privilege('puntocero_backend', 'public.pey_webhook_rejections', 'INSERT')
       or has_table_privilege('puntocero_backend', 'public.pey_webhook_rejections', 'UPDATE')
       or not has_table_privilege('puntocero_backend', 'public.credit_tabs', 'SELECT')
       or not has_table_privilege('puntocero_backend', 'public.credit_tabs', 'INSERT')
       or not has_column_privilege('puntocero_backend', 'public.credit_tabs', 'status', 'UPDATE')
       or has_column_privilege('puntocero_backend', 'public.credit_tabs', 'user_id', 'UPDATE')
       or has_column_privilege('puntocero_backend', 'public.credit_tabs', 'amount_cents', 'UPDATE')
       or not has_column_privilege('supabase_auth_admin', 'public.profiles', 'display_name', 'INSERT') then
        raise exception 'Los permisos de los roles internos no coinciden con el contrato';
    end if;
end;
$$;

select 'OK: perfiles, aislamiento y permisos de PuntoCero' as resultado;
rollback;
