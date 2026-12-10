import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { EditionProvider } from "./context/EditionContext";
import App from "./App";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <EditionProvider>
        <App />
      </EditionProvider>
    </BrowserRouter>
  </StrictMode>,
);
