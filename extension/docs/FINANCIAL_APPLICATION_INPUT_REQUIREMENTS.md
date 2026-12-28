# Financial application input requirements: `bank-batch`

Source folder: `extension/samples/bank-batch` (commit `093030d`). Inspected 29 December 2026.

**This is a sample written for VeriShift.** It is not from a real bank or mainframe,
and its JCL has not been run on a mainframe.

Labels used below:

- **Observed**: written in the files.
- **Measured**: counted from the file bytes.
- **Inferred**: deduced from the files, but not stated by them.
- **Unverified**: nothing in the repository confirms it.

## Source origin and IBM Z Xplore

**Every program, copybook, JCL member and data file in this report is a
repository sample. None was retrieved from IBM Z Xplore or any mainframe.**

| Evidence | Result |
|---|---|
| `README.md` of the sample | "Written for VeriShift demonstrations. It is not from a real bank or mainframe." |
| `manifest.json` | origin `SAMPLE folder "bank-batch" (not read from a mainframe)` |
| Git history | first added in `b4328ad`; line endings changed in `7a94b1d` |

**Comparison with retrieved Z Xplore content:** 234 local files from the
read-only retrieval and the 3 distinct stored data artifacts were searched.
This covers what was retrieved, not the whole system.

| Sample item | Matching live item |
|---|---|
| Any of the sample files (whole content, ignoring line-end style) | none identical |
| The 4 customer records | none contain them |
| `DEMO.BANK.CUSTOMER`, `ACTIVE`, `POSTED` | no such name found |
| `ACCTEXT`, `ACCTINT`, `ACCTRPT`, `RATES.cpy`, the three jobs | none found |
| `ACCTREC` | not found in the listed datasets (also recorded at first discovery) |

**So no sample dataset is mapped to a Z Xplore dataset.** The programs, JCL,
copybooks and `DEMO.BANK` datasets are synthetic repository fixtures.

### Effect on the runner

- The existing text-based runner runs this sample from its text files. **No binary
  conversion is required.**
- Imported Z Xplore data artifacts stay unchanged (bytes, checksums, metadata and
  record framing) and are **not executable**. They are not inputs to this sample.

Two live items look related by name and are **not** part of this application:

- `ZXP.PUBLIC.MASTER.LEDGER` (FB 80, 7 records, 560 bytes, verified live). The
  layout differs from the 15-character account record. Two downloaded utility
  jobs name it: `TAPEBKUP` (`IEBGENER`) and `TAPERST` (`IDCAMS`, `IEBGENER`,
  `IEBCOMPR`). Its field layout is **unknown**.
- `ZXP.PUBLIC.PDS.DATA(ACCTS)`: the text download has 45 lines of 138 to 173
  characters, not the 15-character layout. Its record format and layout are
  **unknown**.

## 1. Jobs, programs and DD statements (observed)

Each job has one step.

| Job | Step | `EXEC PGM=` | DD | `DSN` or `SYSOUT` | `DISP` |
|---|---|---|---|---|---|
| `DLYEXTR` | `EXTRACT` | `ACCTEXT` | `CUSTIN` | `DEMO.BANK.CUSTOMER` | `SHR` |
| | | | `ACCTOUT` | `DEMO.BANK.ACTIVE` | `(NEW,CATLG)` |
| | | | `SYSOUT` | `*` | not coded |
| `DLYINT` | `INTEREST` | `ACCTINT` | `ACCTIN` | `DEMO.BANK.ACTIVE` | `SHR` |
| | | | `POSTOUT` | `DEMO.BANK.POSTED` | `(NEW,CATLG)` |
| | | | `SYSOUT` | `*` | not coded |
| `DLYRPT` | `REPORT` | `ACCTRPT` | `POSTIN` | `DEMO.BANK.POSTED` | `SHR` |
| | | | `SYSOUT` | `*` | not coded |

Job cards, in full:

```
//DLYEXTR  JOB (ACCT),'SAMPLE EXTRACT',CLASS=A
//DLYINT   JOB (ACCT),'SAMPLE INTEREST',CLASS=A
//DLYRPT   JOB (ACCT),'SAMPLE REPORT',CLASS=A
```

There is no `COND`, `IF`, procedure, symbol, `INCLUDE`, in-stream data,
`STEPLIB`, `JOBLIB`, `DCB`, `SPACE` or `UNIT`.

`manifest.json` lists `SYSOUT` with `"disp": "NEW"`. That value is added by the
tool that wrote the manifest; the JCL does not say it.

## 2. Programs and copybooks (observed)

| Program | Copybooks | `SELECT` to DD | Verbs on the file |
|---|---|---|---|
| `ACCTEXT` | `ACCTREC` | `CUSTOMERS` = `CUSTIN` | `OPEN INPUT`, `READ`, `CLOSE` |
| | | `ACTIVES` = `ACCTOUT` | `OPEN OUTPUT`, `WRITE`, `CLOSE` |
| `ACCTINT` | `ACCTREC`, `RATES` | `ACTIVES` = `ACCTIN` | `OPEN INPUT`, `READ`, `CLOSE` |
| | | `POSTED` = `POSTOUT` | `OPEN OUTPUT`, `WRITE`, `CLOSE` |
| `ACCTRPT` | `ACCTREC` | `POSTED` = `POSTIN` | `OPEN INPUT`, `READ`, `CLOSE` |

- Every file is `ORGANIZATION IS LINE SEQUENTIAL`. No `ACCESS MODE` is coded, so
  access is sequential (the COBOL default).
- Every `FD` record is `PIC X(15)`.
- No program `CALL`s another. No `FILE STATUS` is declared.
- `ACCTRPT` writes its report with `DISPLAY`.

## 3. Fields

All fields are unsigned and have no `USAGE` clause, so they are `USAGE DISPLAY`
(one byte per digit or character). `V` is an implied decimal point: it takes no
byte and is not in the data.

### `ACCTREC.cpy`: `ACCOUNT-RECORD`, 15 bytes

| Field | `PIC` | Bytes | Positions | Implied decimals | Meaning from use |
|---|---|---|---|---|---|
| `ACCT-ID` | `9(5)` | 5 | 1-5 | 0 | account number; not checked for uniqueness |
| `ACCT-STATUS` | `X` | 1 | 6 | none | only `A` is kept |
| `ACCT-BALANCE` | `9(7)V99` | 9 | 7-15 | 2 | balance, 0.00 to 9999999.99 |

The currency is not stated.

### `RATES.cpy`: constants, percent

| Field | `PIC` | Bytes | Implied decimals | `VALUE` |
|---|---|---|---|---|
| `SMALL-RATE` | `9V99` | 3 | 2 | 1.50 |
| `LARGE-RATE` | `9V99` | 3 | 2 | 2.25 |

### Working fields declared in the programs, not in copybooks

| Field | Program | `PIC` | Bytes | Implied decimals |
|---|---|---|---|---|
| `END-FLAG` | all three | `X`, value `N` | 1 | none |
| `TOTAL` | `ACCTRPT` | `9(9)V99`, value 0 | 11 | 2 |
| `SHOWN` | `ACCTRPT` | `Z(8)9.99` (edited, real decimal point) | 12 | 2 |

### Processing rules (observed)

1. `ACCTEXT` copies records whose status is `A`.
2. `ACCTINT`: if `ACCT-BALANCE <= 10000`, add 1.50%; otherwise add 2.25%. The
   result is `ROUNDED` to 2 decimals. The rate applies to the whole balance.
3. `ACCTRPT` prints each id and balance, then the total.

There is no `ON SIZE ERROR` and no input validation.

### Record layouts by dataset

| DD | Direction | Layout | Length |
|---|---|---|---|
| `CUSTIN` | input | `ACCOUNT-RECORD` | 15 |
| `ACCTOUT`, `ACCTIN` | output, then input | `ACCOUNT-RECORD`, active accounts only | 15 |
| `POSTOUT`, `POSTIN` | output, then input | `ACCOUNT-RECORD`, balance after interest | 15 |
| `SYSOUT` of `DLYRPT` | report | id, one space, edited balance; last line `TOTAL ` and the sum | 13 to 14 |

The programs share no data in memory and do not call each other; they depend on
one another only through the two intermediate datasets.

## 4. Datasets and access

| Dataset | Role | Written by | Read by | Access | Repository file |
|---|---|---|---|---|---|
| `DEMO.BANK.CUSTOMER` | input | none | `DLYEXTR` | sequential read, `SHR` | `data/DEMO.BANK.CUSTOMER.txt` |
| `DEMO.BANK.ACTIVE` | intermediate | `DLYEXTR` | `DLYINT` | written `(NEW,CATLG)`, read `SHR` | `expected/DEMO.BANK.ACTIVE.txt` |
| `DEMO.BANK.POSTED` | intermediate | `DLYINT` | `DLYRPT` | written `(NEW,CATLG)`, read `SHR` | `expected/DEMO.BANK.POSTED.txt` |
| `SYSOUT=*` | report | `DLYRPT` | none | spool | `expected/DLYRPT.sysout.txt` |

The `expected/` files are comparison results, not inputs. Outside a mainframe
each DD is an environment variable, for example
`DD_CUSTIN=data/DEMO.BANK.CUSTOMER.txt`.

## 5. Input records

The complete input, all synthetic:

```
10001A000500000
10002C000900000
10003A002500000
10004A001000000
```

| Id | Status | Stored digits | Balance | Kept by `DLYEXTR` |
|---|---|---|---|---|
| 10001 | `A` | `000500000` | 5000.00 | yes |
| 10002 | `C` | `000900000` | 9000.00 | no |
| 10003 | `A` | `002500000` | 25000.00 | yes |
| 10004 | `A` | `001000000` | 10000.00 | yes |

The meaning of status `C` is not defined in the programs.

## 6. Record format and encoding

### Repository files (measured)

| File | Records | Characters per record | Bytes | Line ends | Characters |
|---|---|---|---|---|---|
| `data/DEMO.BANK.CUSTOMER.txt` | 4 | 15 | 64 | LF | ASCII only |
| `expected/DEMO.BANK.ACTIVE.txt` | 3 | 15 | 48 | LF | ASCII only |
| `expected/DEMO.BANK.POSTED.txt` | 3 | 15 | 48 | LF | ASCII only |
| `expected/DLYRPT.sysout.txt` | 4 | 13 to 14 | 59 | LF | ASCII only |

`.gitattributes` keeps LF line ends.

SHA-256 of the input begins `f501538f649825c9`.

### Mainframe datasets (unknown)

`RECFM`, `LRECL`, `BLKSIZE`, `SPACE` and the mainframe encoding (code page) are
**unknown**: they are not declared anywhere for the three `DEMO.BANK` datasets. A 15-byte fixed record would match the `FD`,
but that is an inference, not a dataset attribute.

## 7. Job sequence and dependencies

```
DEMO.BANK.CUSTOMER -> DLYEXTR -> DEMO.BANK.ACTIVE -> DLYINT -> DEMO.BANK.POSTED -> DLYRPT -> SYSOUT
```

| Relationship | Basis |
|---|---|
| Which program each job runs, and its DDs and datasets | **Observed** in JCL |
| Which copybooks each program includes | **Observed** in `COPY` statements |
| `DLYEXTR` before `DLYINT` before `DLYRPT` | **Inferred** from one job writing what the next reads. The sample's `README.md` states the same order |
| A later job waits for, or stops after, an earlier one | **Unverified**: no scheduler definition exists |

## 8. Expected outputs

`DEMO.BANK.ACTIVE`:

```
10001A000500000
10003A002500000
10004A001000000
```

`DEMO.BANK.POSTED`:

```
10001A000507500
10003A002556250
10004A001015000
```

Report:

```
10001 5075.00
10003 25562.50
10004 10150.00
TOTAL 40787.50
```

| Id | Calculation | Result |
|---|---|---|
| 10001 | 5000.00 + 1.50% | 5075.00 |
| 10003 | 25000.00 + 2.25% | 25562.50 |
| 10004 | 10000.00 + 1.50% (the limit is included) | 10150.00 |
| **Total** | | **40787.50** |

**Verification:** read from the local validation database on 29 December 2026,
not rerun. One stored COBOL run (GnuCOBOL 3.1.2 in Docker) and five completed
Python runs each produced a report identical to `expected/DLYRPT.sysout.txt`.
One other Python run is incomplete because Docker did not report a sandbox start
within 10 seconds. These runs do not show behaviour on z/OS. The Python in them
was submitted to the run, not generated during it.

## 9. Missing or unresolved

### Needed before this can run on z/OS

| Item | State |
|---|---|
| `RECFM`, `LRECL`, `BLKSIZE`, `SPACE`, `UNIT` for new datasets | missing from JCL |
| Compile and link JCL, load library, `STEPLIB` or `JOBLIB` | missing |
| `LINE SEQUENTIAL` with `DSN=` datasets | **unverified**: IBM Enterprise COBOL associates this organization with z/OS UNIX files. Check before running |
| Rerun and cleanup | no step deletes `ACTIVE` or `POSTED`; a second `(NEW,CATLG)` is expected to fail |
| Real dataset high-level qualifier and permission | `DEMO.BANK` is a placeholder |
| Job sequencing and stop on failure | no scheduler definition |
| Mainframe encoding (code page) | unknown |

### Business rules to confirm

| Item | Current behaviour |
|---|---|
| Source and period of the two rates | constants in `RATES.cpy`; not stated |
| Currency | not stated |
| Meaning of statuses other than `A` | dropped |
| Balance that grows past 9999999.99 | no `ON SIZE ERROR`; high-order digits can be lost |
| Non-numeric id or balance, short or long record | not checked |
| Duplicate account ids | not checked |
| File open, read or write errors | no `FILE STATUS` handling |

### Not covered by the sample data

Rounding (every result is exact), a balance just above 10000.00, zero balance,
maximum balance, empty input, no active accounts and invalid records.

## 10. Files inspected

All under `extension/samples/bank-batch/`:

| Folder | Files |
|---|---|
| `jcl/` | `DLYEXTR.jcl`, `DLYINT.jcl`, `DLYRPT.jcl` |
| `cobol/` | `ACCTEXT.cbl`, `ACCTINT.cbl`, `ACCTRPT.cbl` |
| `copybooks/` | `ACCTREC.cpy`, `RATES.cpy` |
| `data/` | `DEMO.BANK.CUSTOMER.txt` |
| `expected/` | `DEMO.BANK.ACTIVE.txt`, `DEMO.BANK.POSTED.txt`, `DLYRPT.sysout.txt` |
| root | `README.md`, `MANIFEST.md`, `manifest.json`, `.gitattributes` |

Also read, for verification only: stored runs and data artifacts in the local
validation database, and the local Z Xplore downloads kept outside Git.
