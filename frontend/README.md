# React + Vite

## Browser tests

Create a disposable local PostgreSQL database named `flowsmith_e2e` or
`flowsmith_e2e_<suffix>`. Set `E2E_DATABASE_URL` to its PostgreSQL URL.
Run `npx playwright install chromium` and `npm test` from this directory.
Playwright starts the test UI on port 15173, the API on 18000 and the two
connector stubs on 18181 and 18182. All four ports must be free.

This template provides a minimal setup to get React working in Vite with HMR and some Oxlint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the Oxlint configuration

If you are developing a production application, we recommend using TypeScript with type-aware lint rules enabled. Check out the [TS template](https://github.com/vitejs/vite/tree/main/packages/create-vite/template-react-ts) for information on how to integrate TypeScript and Oxlint's TypeScript related rules in your project.
