      * SAMPLE program.
       IDENTIFICATION DIVISION.
       PROGRAM-ID. ACCTRPT.
       ENVIRONMENT DIVISION.
       INPUT-OUTPUT SECTION.
       FILE-CONTROL.
           SELECT POSTED ASSIGN TO POSTIN
               ORGANIZATION IS LINE SEQUENTIAL.
       DATA DIVISION.
       FILE SECTION.
       FD POSTED.
       01 POSTED-LINE PIC X(15).
       WORKING-STORAGE SECTION.
           COPY ACCTREC.
       01 END-FLAG         PIC X VALUE "N".
       01 TOTAL            PIC 9(9)V99 VALUE 0.
       01 SHOWN            PIC Z(8)9.99.
       PROCEDURE DIVISION.
       MAIN-PARA.
           OPEN INPUT POSTED.
           PERFORM UNTIL END-FLAG = "Y"
               READ POSTED INTO ACCOUNT-RECORD
                   AT END MOVE "Y" TO END-FLAG
                   NOT AT END
                       ADD ACCT-BALANCE TO TOTAL
                       MOVE ACCT-BALANCE TO SHOWN
                       DISPLAY ACCT-ID " " FUNCTION TRIM(SHOWN)
               END-READ
           END-PERFORM.
           CLOSE POSTED.
           MOVE TOTAL TO SHOWN.
           DISPLAY "TOTAL " FUNCTION TRIM(SHOWN).
           STOP RUN.
