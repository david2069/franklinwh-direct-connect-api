# Firmware quirks record

`franklinwh_direct_connect_api/data/firmware_quirks.json` records how each aGate firmware
behaves over Direct Connect (sendMqtt, TCP 9000), keyed by firmware and hardware model
([#18](https://github.com/david2069/franklinwh-direct-connect-api/issues/18)). It ships with
the package; nothing is fetched at runtime.

The layout is the same as `franklinwh-modbus`'s `firmware_quirks.json`
([franklinwh-modbus#91](https://github.com/david2069/franklinwh-modbus/issues/91)), so one
reader can handle both. The format was read at `franklinwh-modbus` `origin/develop` `2132281`.

## Layout

- **Behaviours** are keyed by a stable id, for example `reply_snno_echo`. An id is never
  reused or renamed.
- Each behaviour has:
  - `point`: the command and fields;
  - `description`;
  - `our_assessment`, with its `basis`;
  - `vendor_position`;
  - `library_handling`, keyed by repo;
  - `detectable_by_read`, where a read can tell the behaviour apart.
- Each behaviour lists **observations**. Each observation gives:
  - `firmware`: the `V..R..B..D..` part of `IBG_VER`;
  - `agate_model`: the raw `1102` `SyHdVersion` code as read, for example `SyHdVersion 102`.
    The code is used rather than a product name, because the code is what the library
    reads. That 102 means "aGate X-01-AU" comes from a cloud catalogue, not from a vendor
    document;
  - `apower_model`: `null` where no aPower model was recorded, which means unknown, not
    "any". No aPower or aPower S model has been established over Direct Connect yet.
    `PE_HW_VER` reads `[2]` on the reference site, but that it names the aPower model is
    inferred (see [Firmware map](FIRMWARE_MAP.md) §3);
  - `value`, `status`, `site_count` and `refs`;
  - `date` and `note` where they are known.
- A firmware change adds an observation; old ones stay. Nothing is deleted.

The two model fields are this library's additions. The Modbus record keys by firmware alone.

## Rules

- **Status** is one of `documented`, `measured`, `reported`, `inferred` or `speculation`.
  Only `documented` and `measured` may change behaviour.
- **Unknown is not "no quirks".** A firmware, or a firmware and model pair, that has never
  been observed returns `None`. A caller keeps its current behaviour and does not infer.
- **Public facts only.** Every ref is a public issue (`david2069/<repo>#N`) or a file in
  this repo. Nothing comes from `tests/results/` or other local files, and there are no
  site identifiers. A test enforces the refs.
- **Updates** come by pull request, after the measurement is on a public issue or in this
  repo. A message relayed between sessions is not a source.
- **One site.** Every observation so far is from one reference site (`site_count` 1). It is
  a record of that site, not a release map for the product.

## Use

```python
from franklinwh_direct_connect_api import DirectConnectClient
from franklinwh_direct_connect_api.quirks import agate_model_key, quirks_for

with DirectConnectClient("<AGATE_IP>") as c:
    fw = c.firmware()
q = quirks_for(fw["IBG_VER"], agate_model=agate_model_key(fw.get("SyHdVersion")),
               actionable_only=True)
if q is None:
    ...                                   # unknown firmware or model: keep today's behaviour
elif "reply_snno_echo" in q:
    q["reply_snno_echo"][0]["value"]      # 'reliable on 1102 and 1302 only; ...'
```

The library does not act on this record yet. The client's behaviour is still set in code;
the record documents it.

## Not entered, and why

| Candidate | Why not |
|---|---|
| `1701` `fhpRatePower`, `genRatePower` and `solarInvRatePower` read 0 | The catalog note says the firmware was not recorded (2026-09-22). #18 names `V10R01B04D00`, but nothing in this repo supports that, so the observation has no firmware key. |
| `1205` `sunsMdEn` ON needed a reboot "on older firmware" | Firmware not recorded. Only the `V12R02B30D06` behaviour is entered. |
| `1701` grid-limit write "not stored with Debug Mode off on earlier firmware" | Firmware not recorded. Only the `V12R02B60D00` result is entered. |
| `1113` replies taking several seconds | No public record yet. |
| aPower S (hybrid) behaviour | No capture from an aPower S site yet. |
