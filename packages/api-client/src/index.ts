import createClient from "openapi-fetch";
import type { paths, components } from "./schema";

export type { paths, components };

export type ApiClientOptions = {
  baseUrl?: string;
  getAccessToken?: () => string | null;
};

export function createTorranceClient(options: ApiClientOptions = {}) {
  const client = createClient<paths>({
    baseUrl: options.baseUrl ?? "",
  });

  if (options.getAccessToken) {
    const getToken = options.getAccessToken;
    client.use({
      onRequest({ request }) {
        const token = getToken();
        if (token) {
          request.headers.set("Authorization", `Bearer ${token}`);
        }
        return request;
      },
    });
  }

  return client;
}
