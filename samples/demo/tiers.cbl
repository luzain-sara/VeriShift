       IDENTIFICATION DIVISION.
       PROGRAM-ID. G.
       DATA DIVISION.
       WORKING-STORAGE SECTION.
       01 RAW PIC X(10).
       01 N PIC S9(5)V99.
       01 T PIC S9(7)V99.
       01 E PIC -(6)9.99.
       01 W PIC -Z(7)9.99.
       01 BAND PIC X(4).
       PROCEDURE DIVISION.
           ACCEPT RAW.
           COMPUTE N = FUNCTION NUMVAL(RAW).
           IF N > 50
               DISPLAY "HIGH"
           ELSE
               DISPLAY "LOW"
           END-IF.
           STOP RUN.
