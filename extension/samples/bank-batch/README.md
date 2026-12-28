# SAMPLE application: daily account batch

Written for VeriShift demonstrations. It is not from a real bank or mainframe.

`DLYEXTR` (job 1) keeps the active accounts, `DLYINT` (job 2) adds interest and
`DLYRPT` (job 3) totals them. Each job reads the dataset the previous one wrote.

The COBOL runs with GnuCOBOL on a computer, where each DD name is an
environment variable (`DD_CUSTIN=data/DEMO.BANK.CUSTOMER.txt`). The JCL has not been
run on a mainframe.
