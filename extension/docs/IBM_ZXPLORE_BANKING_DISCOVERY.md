# IBM Z Xplore banking discovery

28 December 2026. Read-only. Nothing was submitted, uploaded or changed on any mainframe.

## Answer

**Can we retrieve a complete banking application from IBM Z Xplore through Zowe
and modernize it with VeriShift Connect?**

**Not established: there is no Zowe connection on this computer**, so nothing was
read from IBM Z Xplore. The public COBOL Programming Course, which was checked
instead, **does not contain a complete banking application**.

## 1. Zowe connection status

Not connected.

- **First check:** no Zowe CLI, no profile, no Zowe extension in VS Code.
- **Later the same day:** the Zowe CLI was installed and
  `extension/zowe.config.json` was created, but its host is empty, so there is
  nothing to connect to. In PowerShell use `zowe.cmd`, because `zowe.ps1` is
  blocked. Do not change the execution policy for this.
- One later attempt to run the status and list commands was stopped before it
  reported anything.
- The config file holds personal mainframe settings. It is now excluded from Git
  and from the VSIX.

**Still needed:** the z/OSMF host, port and user ID shown in your own Z Xplore
account or welcome message, and your password typed into Zowe's own prompt. A
web search of public Zowe and IBM documentation found no published Z Xplore host.

## 2. Commands executed

| Command | Result |
|---|---|
| `zowe zos-files list data-set "ZXP.PUBLIC.*"` | `zowe: command not found` (exit 127) |
| `zowe zos-files list all-members "ZXP.PUBLIC.SOURCE"` | `zowe: command not found` (exit 127) |
| `zowe zos-files list all-members "ZXP.PUBLIC.JCL"` | `zowe: command not found` (exit 127) |

## 3 to 7. IBM Z Xplore inventory

Accessible datasets, COBOL members, copybooks, JCL and input or output datasets:
**none retrieved**. Whether `ZXP.PUBLIC.SOURCE` or `ZXP.PUBLIC.JCL` exist was not
checked.

## Public course source (GitHub, not from Z Xplore)

`openmainframeproject/cobol-programming-course`, commit `780b1c9` (15 October 2026).

| Course | Contents | Data | What it is |
|---|---|---|---|
| #1 Getting Started | Reading material | none | Setup |
| #2 Learning COBOL, `Labs/` | `cbl/*.cobol`, `jcl/*.jcl`, `jclproc/` | `data/data` | Separate exercises. Many read the same account file and print a report |
| #3 Advanced Topics, `Labs/` | `CBLDB21` to `CBLDB23`, JCL | DB2 tables | Separate DB2 exercises |
| #3 Challenges, `Debugging/` | `CBL0106`, `CBL0106C` | account file | Debugging exercise |
| #4 Testing, `Labs/` | `DEPTPAY`, `EMPPAY`, JCL | none | Testing exercises (payroll) |

No copybook files (`.cpy`) were found. The DB2 programs include `SQLCA`, which
DB2 supplies.

### 8. Dependency chain: `CBL0010`

```text
CBL0010J (JCL)
 ├─ step COBRUN: procedure IGYWCL (compile and link) <- &SYSUID..CBL(CBL0010)
 └─ step RUN (only if RC = 0): CBL0010
      input  ACCTREC <- &SYSUID..DATA   (course file Labs/data/data)
      output PRTLINE -> printed report
      next job: none
```

| Application | JCL | COBOL | Copybooks | Input | Output |
|---|---|---|---|---|---|
| Account report | `CBL0010J` | `CBL0010` | none | `&SYSUID..DATA` | `PRTLINE` (print) |

## 9. Account-processing lab findings

- `CBL0010` reads account records, keeps totals of limits and balances, and prints
  a report with today's date.
- `CBL0001` to `CBL0012` are stages of the same report exercise, not a chain of
  jobs. None writes a dataset that another job reads.
- `data/data` is 7,650 bytes of EBCDIC text mixed with packed-decimal numbers,
  consistent with 45 records of 170 bytes.

## 10. Banking operations supported by the source checked

| Operation | Evidence in the public course |
|---|---|
| Customer account processing | Account report only (read and print) |
| Account maintenance | Not found |
| Interest calculation and posting | Not found |
| Transaction processing | Not found |
| Loan servicing | Not found |
| Fee calculation | Not found |
| Financial reconciliation | Not found (totals only) |
| Statement generation | Not found (a summary report, not statements) |

This is from file names, JCL and a reading of `CBL0010`; not every program was
read line by line.

## 11. Compatibility with VeriShift

Checked on `CBL0010` only. Nothing was executed or translated.

| Item | Result |
|---|---|
| Connect reads the JCL | Partly. Finds `CBL0010`, but reports: `IGYWCL` not expanded, `&SYSUID` not substituted, `IF/ELSE` not supported |
| Backend accepts the JCL | Expected to refuse it: its reader rejects procedures, `IF` statements and member names. Read from the code, not run |
| Compile with GnuCOBOL 3.2 | **Fails** (syntax check): `line 10: syntax error, unexpected ENVIRONMENT`, after the `AUTHOR` paragraph |
| Input data | EBCDIC with packed decimals; our workflow inputs are text |
| Comparing results | The report prints the current date, so outputs differ between days |
| DB2 labs | Need DB2; our sandbox has none |

So this lab cannot go through the pipeline unchanged.

## 12. Licensing and reuse

- **Public course:** Creative Commons Attribution 4.0 (`LICENSE`; JCL headers say
  `CC-BY-4.0`). Copying and changing are allowed with credit to "Contributors to
  the COBOL Programming Course", a link to the licence and a note of changes.
- **IBM Z Xplore:** the platform's own terms page
  (`ibmzxplore.skillsnetwork.site/terms-conditions-and-privacy-notice`) **could
  not be read** (certificate error). The general IBM website terms
  (`ibm.com/legal/terms`) limit use to non-commercial and forbid mirroring the
  site's content. Whether they cover lab datasets is not confirmed.
- **Do not copy anything from Z Xplore into our repository** until those terms
  have been read and permission is clear. The course licence does not cover
  IBM-hosted copies.

## 13. Screenshots

None: there is no connection to show. After connecting:

1. Install the **Zowe Explorer** extension in VS Code and open its view.
2. Under **Data Sets**, search with the filter `ZXP.PUBLIC.*`.
3. Expand `SOURCE` and `JCL` if they appear.
4. Capture the tree only. Keep your user ID, host and any password out of the picture.

## 14. Blockers and recommendations

**To connect** (do this yourself; never paste the password into a chat or a file):

1. Sign in to Z Xplore and note the host, z/OSMF port and your user ID.
2. In `extension/zowe.config.json`, set `host` and the `zosmf` port to those values.
3. `zowe.cmd config secure` to type your user ID and password.
4. `zowe.cmd zosmf check status`, then the three list commands above with `zowe.cmd`.

**Recommendation:** keep `bank-batch` as the demo. It already has recorded
translations and matching results (see `BANKING_WORKFLOW_INVENTORY.md`). Treat
Z Xplore material as optional until the connection and the terms are sorted out.
