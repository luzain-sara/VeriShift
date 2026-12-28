# IBM Z Xplore: what was found and what can run

28 December 2026. Read-only. Nothing was uploaded, changed or executed on the
mainframe. No downloaded program was executed locally. Downloads stay outside Git.

## Summary

- Sign-in and listing succeeded: 41 entries under `ZXP.PUBLIC`, 69 members
  downloaded, 8 sequential datasets read (only their line counts were recorded).
- **No complete banking application was found** in what was inspected.
- **No discovered program can be run by VeriShift as it is.**
- `CBL0010`, `CBL0010J` and `ACCTREC` were not found.

**Second pass:** the remaining source and JCL members and four sequential
datasets have since been downloaded, but **not yet analysed**; the findings below
come from the first pass. The backend's dataset, member list and member routes
work against the live system, as do the content routes added later.

## Candidates

| Candidate | What it does | Banking? |
|---|---|---|
| `P3ZAMBT1` (job `AUSGABE`) | Training exercise: adds up to four amounts on each record and writes a `;`-separated report. Field names suggest insurance policies | Closest to financial processing; not banking |
| `CBL0001` (program `NAMES`) | Joins a first-name file and a last-name file | No |
| `CBLDB21`, `CBLDB22`, `CBLDB23` | Account reports from a DB2 table (limit, balance) | Account reporting; needs DB2 |
| `JSONCBL` (job `JSONJCL`) | Reads grocery inventory as JSON | No |
| `CICSCOB`, `DFH0STAT` | CICS programs; the second prints CICS statistics | No |
| `ZXPCOBOL` | Embedded SQL exercise | No |

`MASTER.LEDGER` was readable (8 lines at first discovery), but its field layout
is unknown. No downloaded program was found to refer to it.

**Correction (29 December 2026):** an earlier version said no downloaded job refers
to it either. That came from the first pass. Two utility jobs in `ZXP.PUBLIC.JCL`
do:

| Job | How it refers to `ZXP.PUBLIC.MASTER.LEDGER` | Programs run |
|---|---|---|
| `TAPEBKUP` | input of a copy to `&SYSUID..ARCHIVE.LEDGER` | `IEBGENER` |
| `TAPERST` | compared with `&SYSUID..RESTORED.LEDGER` in step `COMPARE` | `IDCAMS`, `IEBGENER`, `IEBCOMPR` |

Both downloaded copies contain unfilled `GAP` placeholders, so they are not
complete jobs as found. They are backup and restore utilities: they **do not
constitute a financial application**, and they are unrelated to the synthetic
`bank-batch` sample (`FINANCIAL_APPLICATION_INPUT_REQUIREMENTS.md`).

## Program, job and dependency map

```text
AUSGABE (JCL)      procedure IGYWCLG (compile, link, run)
  compile          &SYSUID..COBOL.SOURCE(P3ZAMBT1)
  input  EINGABE   &SYSUID..DATA.EINGABE
  output AUSGABE   printed

JSONJCL (JCL)      procedure IGYWCL, then PGM=CBLJSON if the compile succeeds
  compile          &SYSUID..CBL(CBLJSON)   (the source seen is SOURCE(JSONCBL))
  input  SYSIN     inside the JCL
  output FLYRFILE  printed (the program assigns FLYYFILE, a different name)

CBL0001            no job found among the downloads
  input  FNAMES, LNAMES     members of these names exist in ZXP.PUBLIC.INPUT
  output COMBINED

CBLDB21..23        DB2 tables; CBLDB22 also reads RECIN, CBLDB23 reads CARDIN
DFH0STAT           COPY DFHAID, DFHBMSCA, DFH0STCM, DFH0STMD, DFH0STSD,
                   DFHSTGDS, DFHXMGDS (CICS libraries, not downloaded)
```

No COBOL `CALL` to another application program was found. No job passes a dataset
to another job among the COBOL candidates. The other downloaded jobs run utilities
(`IDCAMS`, `IEBGENER`, `SORT`, `ADRDSSU`, `IEFBR14`) or the course grading
procedure. `REXX2`, saved as COBOL, is a REXX script.

## Datasets

| Dataset | Role | Format observed |
|---|---|---|
| `ZXP.PUBLIC.SOURCE`, `DB2.CBL` | Programs, mixed with other text | partitioned |
| `ZXP.PUBLIC.JCL`, `LEARN.JCL`, `OMP.JCL`, `VSAM.JCL`, `AUTOMATE.JCL` | Jobs | partitioned |
| `ZXP.PUBLIC.INPUT`, `PDS.DATA`, `DATA` | Data held as members | partitioned |
| `ZXP.PUBLIC.MASTER.LEDGER` | Unknown | sequential, 8 lines of text |
| `ZXP.PUBLIC.SAMPDATA` | Unknown | sequential, 1001 lines of text |
| `ZXP.PUBLIC.LEARN.SYSLOG` | System log | sequential, 4955 lines of text |
| `ZXP.PUBLIC.DB2.DATA`, `SEQ.DATA` | DB2 exercise data | sequential; 390 non-text characters each, so **do not treat as text** |
| `ZXP.PUBLIC.ISPF3.VSAMDS1`, `VSAMDS2` | VSAM exercise | VSAM, not readable this way |
| `ZXP.PUBLIC.RACF.CLOSED` | Not opened | the server refused (HTTP 500) |

Record format and length are not recorded yet; the second pass saves them.

## Compatibility with VeriShift

Backend `365366a`, analysis only. Nothing was executed.

| Case | Accepted? | Reasons |
|---|---|---|
| `AUSGABE` as found | No | procedure `IGYWCLG`; `COBOL.` and `GO.` DD names |
| `JSONJCL` as found | No | procedure, `IF`, `PARM=`, DD parameters |
| `P3ZAMBT1` with our own one-step JCL | No | `ASSIGN TO UT-S-EINGABE` is not a plain DD name |
| `CBL0001` with our own one-step JCL (`PGM=NAMES`) | No | files are sequential, our test data is line by line; GnuCOBOL also rejects a missing period after `PROGRAM-ID` |

Making any of these run means changing IBM's source or extending the Engine.
**Keep `bank-batch` as the executable demo** and show Z Xplore as discovery.

## Retrieval through the VS Code extension

| Step | State |
|---|---|
| Choose libraries and members, then Discover Jobs | Tried live |
| Open and save a member | Tried live |
| Save and import a sequential dataset or member as data | Tried live on `MASTER.LEDGER` and `INPUT(FNAMES)` |
| Run a workflow from imported data | Not implemented in the backend |

Member 2 added the dataset content routes and data import in `dca4fe6`. What is
still needed is execution from those stored bytes.
