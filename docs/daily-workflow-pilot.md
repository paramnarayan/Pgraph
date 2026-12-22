# Personal workflow pilot

Use this checklist to evaluate Pgraph with individual developers and AI-agent users before calling the personal release validated.

## Five-minute setup

Ask the participant to install Pgraph from the checkout using the README, initialize a workspace, launch the browser and generate an MCP configuration. Record the minutes required, where they needed assistance and any setup errors. Test the initial graph is empty and run the demonstration only in its dedicated workspace.

## One-week tasks

Ask the participant to use their own local project data:

1. Save a project owner, a task, a deadline and a dependency.
2. Retrieve a fact through their usual MCP agent in a fresh conversation.
3. Change a deadline through the fact library and find the previous version in history.
4. Import a Markdown or text note and approve only the facts they want to keep.
5. Add an alias and search for that entity by its alternative name.
6. Create a second workspace and verify knowledge is isolated.
7. Export data, create a backup and restore the backup into a new workspace.

Do not request the participant's private notes or database. Collect counts and anonymized descriptions of problems unless they explicitly choose to share example text.

## Measurements

| Metric | Record |
| --- | --- |
| Installation and MCP setup | Minutes and manual help required |
| Daily use | Days used and number of knowledge operations |
| Retrieval | Correct evidence and final answers on user-selected questions |
| Corrections | Number of incorrect facts changed or rejected |
| Data management | Success of workspace isolation, export and restore |
| Usability | Missing features, confusing controls and errors |
| Continued use | Whether the participant would keep Pgraph |

The target for supported questions is at least 90% complete evidence recall and 80% correct final answers. Use previously unseen questions and keep retrieval recall separate from model answer accuracy.

## Status

The development smoke tests cover installation, fact management, MCP recall, local model embeddings and backup/restore. Independent participant feedback and the week-long pilot have not yet been collected.
