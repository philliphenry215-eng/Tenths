import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.tsx";
import "./styles/theme.css";
import { initPopoverEnhancements } from "./utils/popoverSetup.ts";

void initPopoverEnhancements();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
