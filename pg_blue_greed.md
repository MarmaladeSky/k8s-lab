# PostgreSQL major upgrade with minimal downtime

An idea for later. Nothing here is implemented or tested.

Applications connect through PgBouncer. A new cluster, `pg-green`, follows
`pg-blue` through logical replication. During the switch, queries wait in
PgBouncer instead of failing.

## Prepare

1. Put PgBouncer in front of `pg-blue` and connect all applications through it.
2. Create `pg-green` on the new version with the same schema and logins.
3. Start replication from blue to green and wait until green is in sync.

## Switch

4. Pause PgBouncer.
5. Make blue read-only and kill all remaining connections except replication.
6. Wait until green has received everything.
7. Copy the sequences to green. Logical replication doesn't include them.
8. Turn off the replication.
9. Point PgBouncer at green.
10. Resume PgBouncer.

If anything fails before step 10, make blue writable, point PgBouncer back to it
and resume.

## Finish

11. Record the new address in `gitops`.
12. Back up green. Delete blue once green is proven.

## Notes

- CloudNativePG covers the green cluster, schema import, publication, subscription
  and sequence copy. Steps 4–10 need a small script.
- The CloudNativePG `Pooler` is tied to one cluster, so PgBouncer needs its own
  deployment. It must run in transaction mode.
- Tables need a primary key or another replica identity. Schema changes and large
  objects aren't replicated.
- Configure backups and logical slot synchronization on `pg-blue` first.
