import type { IncomingMessage, ServerResponse } from "node:http";

export function metrics(req: IncomingMessage, res: ServerResponse, next: (error?: unknown) => void): void;
export function timeQuery<T>(run: () => PromiseLike<T>): Promise<T>;
export function callDependency<T>(dependency: string, run: () => PromiseLike<T>): Promise<T>;
