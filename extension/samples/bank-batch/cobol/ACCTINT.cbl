      * SAMPLE program.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ACCTINT.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT ACTIVES ASSIGN TO ACCTIN
               ORGANIZATION IS LINE SEQUENTIAL.
           SELECT POSTED ASSIGN TO POSTOUT
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD ACTIVES.
       01 ACTIVES-LINE PIC X(15).
       FD POSTED.
       01 POSTED-LINE PIC X(15).
       WORKING-STORAGE SECTION.
           COPY ACCTREC.
           COPY RATES.
       01 END-FLAG         PIC X VALUE "N".
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT ACTIVES OUTPUT POSTED.
           PERFORM UNTIL END-FLAG = "Y"
               READ ACTIVES INTO ACCOUNT-RECORD
                   AT END MOVE "Y" TO END-FLAG
                   NOT AT END
                       IF ACCT-BALANCE <= 10000
                           COMPUTE ACCT-BALANCE ROUNDED = ACCT-BALANCE
                               + ACCT-BALANCE * SMALL-RATE / 100
                       ELSE
                           COMPUTE ACCT-BALANCE ROUNDED = ACCT-BALANCE
                               + ACCT-BALANCE * LARGE-RATE / 100
                       END-IF
                       WRITE POSTED-LINE FROM ACCOUNT-RECORD
               END-READ
           END-PERFORM.
           CLOSE ACTIVES POSTED.
           STOP RUN.
