# Architectural principles

These rules apply to all work in this repository.

- Keep the application hosting-provider agnostic. It must be possible to run it on a compatible host using standard tooling.
- Do not introduce a mandatory paid third-party service without the project owner’s explicit approval.
- Do not hardcode domain names, hosting providers, credentials, or provider-specific URLs in application or shared deployment code. Keep secrets out of source control. Documentation may name providers and link to their official instructions when describing optional deployment paths.
- Make deployment settings configurable through environment variables. Document the required variables, optional variables, and safe defaults. Supply secret values through the runtime environment.
- Prefer maintained, open-source libraries where practical.
- Design databases and uploaded media so they can be backed up, restored, and moved to another host. Document portable backup and restore procedures and verify that content and media references survive migration.
- Before implementing a third-party dependency, tell the project owner what it is used for, whether it is required, any recurring costs, and any vendor lock-in or migration constraints.
- Treat Render as one possible deployment option. The application must run independently of Render and its services.
