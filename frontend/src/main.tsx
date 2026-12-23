import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import ParticleBackground from "./components/ParticleBackground";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <ParticleBackground />
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
