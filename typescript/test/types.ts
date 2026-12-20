// SPDX-License-Identifier: Apache-2.0
// Checked by tsc only: what a call returns and accepts.

import { type components, createOpenClient } from "../src/index.ts";

type Schemas = components["schemas"];
type Same<A, B> =
  (<T>() => T extends A ? 1 : 2) extends <T>() => T extends B ? 1 : 2 ? true : false;

function is<T extends true>(_holds?: T): void {}

export async function checkTypes(): Promise<void> {
  const open = createOpenClient({ clientId: "a", clientSecret: "b", scopes: ["ratings:read"] });

  const ratings = await open.GET("/api/v1/partner/players/{code}/ratings", {
    params: { path: { code: "P-7K3M-QX9H" } },
  });
  is<Same<typeof ratings.data, Schemas["PlayerRatingsOut"]>>();
  is<Same<typeof ratings.data.demonstration, boolean>>();
  is<Same<typeof ratings.response, Response>>();

  const listed = await open.GET("/api/v1/partner/organizers");
  is<Same<typeof listed.data, Schemas["PartnerOrganizerOut"][]>>();

  // Two success statuses with one body type.
  const body = { platform_player_id: "made-up" };
  const linked = await open.PUT("/api/v1/me/platform-link", { body });
  is<Same<typeof linked.data, Schemas["PlatformLinkOut"]>>();

  const voided = await open.DELETE("/api/v1/partner/matches/{code}", {
    params: { path: { code: "M-7K3M-QX9H" } },
  });
  is<Same<typeof voided.data, undefined>>();

  // A field with a default may be left out of a request.
  await open.POST("/api/v1/partner/matches", {
    body: {
      external_id: "made-up-1",
      played_on: "2026-12-01",
      format: "singles",
      team_a: [{ code: "P-7K3M-QX9H" }],
      team_b: [{ code: "P-4F8N-2WTC" }],
      games: [{ team_a: 11, team_b: 7 }],
    },
  });

  // @ts-expect-error: the code is required.
  await open.GET("/api/v1/partner/players/{code}/ratings");
  // @ts-expect-error: not a path of the partner API.
  await open.GET("/api/v1/me/partner-applications");
  // @ts-expect-error: this path has no DELETE.
  await open.DELETE("/api/v1/partner/organizers");
  // @ts-expect-error: the body is missing a field.
  await open.PUT("/api/v1/me/platform-link", { body: {} });

  createOpenClient({ accessToken: "t" });
  // @ts-expect-error: a player's token or the application's credentials, never both.
  createOpenClient({ accessToken: "t", clientId: "a", clientSecret: "b", scopes: [] });
  // @ts-expect-error: the scopes are missing.
  createOpenClient({ clientId: "a", clientSecret: "b" });
}
