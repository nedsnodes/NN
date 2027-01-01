Owner: tools_manager

Parent: [tools\_\_AA](../tools__AA.md)

Read to change: [tools\_\_HLD](./tools__HLD.md)

---

# Managing NN's Tools

The jobs that only tools\_manager has. The rules for everybody who changes our tools, and the pages on how they work, are in [tools\_\_HLD](./tools__HLD.md).

- Go ahead without asking in two cases: the code breaks a promise in tools\_\_contract (Drive only) and the fix makes a write safer; or you add a small read-only field or option, with its contract line, and a test if [tests\_worth\_writing\_rules](../../test_systems/docs/tests_worth_writing_rules.md) asks for one. Ask nn-leader about any other change that lets an agent do something it can't do today, and before you change a promise.
- Run nn-gdocs check-table-widths by hand, after a bulk edit or when the `user` mentions a wide table. It has no schedule. Fix each table that it lists with nn-gdocs format-tables DOC.
