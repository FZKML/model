// Independent canonical producer: shares no code with src/fzkml_common.
// Reads JSON documents, one per line, and prints envelope and payload digests.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const canon = (value) => {
  if (Array.isArray(value)) return `[${value.map(canon).join(",")}]`;
  if (value !== null && typeof value === "object") {
    // The default sort compares UTF-16 code units, as RFC 8785 requires.
    const members = Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canon(value[key])}`);
    return `{${members.join(",")}}`;
  }
  return JSON.stringify(value);
};
const hash = (domain, value) =>
  "sha256:" + createHash("sha256").update(`${domain}\n${canon(value)}`, "utf8").digest("hex");

for (const line of readFileSync(0, "utf8").split("\n").filter(Boolean)) {
  const { envelope, payload } = JSON.parse(line);
  const { digest, ...body } = envelope;
  console.log(`${hash("fzkml.envelope.v1", body)} ${hash("fzkml.payload.v1", payload)}`);
}
