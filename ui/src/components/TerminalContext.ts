import { createContext } from "react";

export const TerminalContext = createContext<((command: string) => void) | null>(null);
