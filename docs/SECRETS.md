# Secrets & shared-computer hygiene

Grok Bot gives **one Linux computer per account member**. All of that member's Bots share:

- `/workspace` files
- browser sessions
- CLI credentials

## Rules

1. **Do not** put API keys, passwords, tokens, or private keys under `/workspace`.
2. Use **Grok Bot secret cards / secure secret requests** for credentials.
3. Treat digests and notes in `/workspace` as **readable by every Bot** on the account.
4. Prefer connectors/plugins over saving session cookies into files.
5. When a project ends, delete leftover files under `/workspace` that other Bots should not see.

## Digests

`gb doc` writes under `/workspace/digests` by default. Digests may contain sensitive document content—same sharing rules apply.
