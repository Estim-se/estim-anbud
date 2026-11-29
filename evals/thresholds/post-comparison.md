# Comparing Kalkyl's posts with the customer's calculation

Committed before anyone opens the customer's calculation. These rules cover the ten stored Kalkyl runs of co-001/t-0001,
`kalkyl-t-0001-devcheck-k01` to `k10` (harness 4976e39). They compare, and set no mark: nothing here passes or fails an
engine. Post texts, amounts and results stay private.

## Order

1. These rules are merged. Before anyone opens the calculation, the sha256 of each of the five kit files is
   recorded: this file, the blank pairing sheet, its row list, the blank key template and the scoring script.
2. The calculation is stored unopened with `anbud answers add`, which needs a frozen prediction.
3. The key is made from the calculation. **Nobody who makes it may see any Estim output, the pairing sheet included,
   until the key is finished and its sha256 is recorded.**
4. The posts are then paired in the sheet. Its sha256 is recorded before anything is scored.
5. Once its hash is recorded, a file never changes. A correction is a new file with its own hash and the reason, and
   the results from every scored version are reported. The kit can't change after the key is recorded. A new key means
   recording the filled sheet again. The script scores nothing if a hash doesn't match or was recorded out of order.

## The key

- **Total:** the customer's total before markup, never the bid. No markup or VAT is included.
- **Rows:** each row is a `post`, an `option`, `excluded` work, or a cost `outside` the posts (such as site setup,
  travel, design or a discount). Subtotals are left out, so nothing counts twice.
- **Each row has** a unique id, a text and its cost before markup in kronor and öre. A post with no cost isn't
  guessed: the key stays unfinished until the customer's calculation answers it. Unit and quantity are the customer's
  own, and are left empty when the calculation has none. Quantities and post costs are zero or more. A discount is an
  outside cost below zero.
- **Check:** posts plus outside costs must equal the customer's total before markup, to the öre. If they don't,
  nothing is scored.
- **Recorded with it:** the calculation's version and date, and two answers of `yes`, `no` or `unknown`: had anyone
  who made the calculation seen any Estim output, and had anyone who made the key? Unless both answers are `no`, the
  comparison isn't independent evidence. **Even then it isn't blind:** the runs' results were known when these rules
  were written.

## Pairing

A sheet row is one distinct post text with its unit, scope, object type and type code, from any of the ten runs. It is
paired once, for every run that has it. The sheet hides quantities, prices, totals and how many runs have the row.
In the text, numbers that stand alone or are joined to a quantity unit or an x are masked, except standalone numbers
before a technical unit such as V or mm². So are the words två to tolv. Rows that look the same once masked are
numbered as variants. Reworded rows for the same work may pair with the same customer row. The sheet records who
paired, by role, and whether they had seen Estim's quantities, prices or totals for this project: `yes`, `no` or
`unknown`.

| Status | Meaning |
|---|---|
| Same work | Both cover the same work, all of it |
| Part | They share some work, but at least one side also has work that the other doesn't |
| Unclear | They may be the same work, but the texts don't settle it |
| Only Estim | No customer row covers this work |
| Only customer | No Estim row in the sheet covers this work |

- **Complete:** every sheet row has one status, and every customer post is either paired or listed as only customer.
  Otherwise nothing is scored. Outside costs are never paired.
- **Groups:** in each run, rows linked directly or through other rows form one group, and each row and its money
  counts once. One-to-one, one-to-many and many-to-one groups are allowed. A group with several rows on both sides
  can't be split. If a group's pairs have different statuses, it takes the weakest: unclear, then part, then same work.
- **Units** must match, or the sheet needs a factor (customer units per Estim unit, above zero) with its reason,
  written before its hash is recorded. A factor is refused where the units match, and it can't stand in for a unit the
  customer left out. These spellings match: st, styck, stycken and stk; m, meter, lpm and
  löpmeter; m2, m² and kvm; h, tim, timme and timmar. The customer rows in a group must all use the same unit.
- **Adding quantities:** when a group has several rows on one side, their quantities are added only if the sheet says
  that each row counts the same item (for example, in different places). Parts of one item are never added: a socket
  and its frame aren't two sockets.

## Each run

- A sheet row is scored only in the runs that have it. Posts in one run that share a row are added together.
- A customer post whose paired rows are all missing from a run is only customer in that run.

## Coverage

Coverage is measured over the customer's posts, by count and by the customer's money before markup. Each post counts
once, whether or not Estim has priced it.

- **Low:** posts in groups with the status same work. **High:** low plus posts in part and unclear groups.
- **Quantity:** a same-work post with no quantity is found scope, but its quantity isn't right. A quantity is right
  only in a comparable group (below) where both sides' quantities are equal after any factor. Posts with different
  quantities, and posts whose quantities can't be compared, are reported apart.

## The gap, customer minus Estim

The gap is the customer's total before markup minus the run's total. For each group, C is the customer's cost, E is
Estim's, Q is quantity (with Estim's converted by any factor), and P = cost ÷ quantity. Each group or row goes on the
first line that fits:

| Line | Amount |
|---|---|
| Only customer | C |
| Only Estim | −E (0 without a price) |
| Posts Estim hasn't priced: no Estim post in the group has a price, whatever its status | C |
| Unclear pairs | C − E |
| Part pairs | C − E |
| Groups that can't be split: several rows on both sides, only some Estim posts priced, a missing or zero quantity, a missing customer unit, units that don't match and no factor, or quantities that can't be added | C − E |
| Comparable groups (same work, everything above in order): quantity | (Qc − Qe) × Pc |
| Comparable groups: time and price | Qe × (Pc − Pe) |
| Costs outside the posts | the customer's amount |

- **Adding up:** P isn't rounded. In each group, the quantity amount is rounded half up to the öre (ties away from
  zero), and time and price takes the rest of C − E. **The lines must add up to the gap to the öre.** Otherwise
  nothing is reported.
- **No hidden errors:** each line also shows the sum of the absolute amounts of its groups and rows, and the total of
  these is reported. In a comparable group, quantity and time and price count separately. This doesn't show
  differences that cancel inside one group's C or E.
- **Unclear pairs** never go into quantity or time and price. They count in high coverage, not in low.
- **Prices:** Estim's prices and times come from its default list. A price difference says nothing about which price
  is right.

## Options and excluded work

These are in neither total, and in neither the coverage nor the gap. Each is listed separately, by count and, where
there is an amount, by money. On Estim's side, `option` is an option, and `excluded` and `other_trade` are excluded
work. `included` and `unclear` posts are in Estim's total, so they compare with the customer's posts.

A pair across these lists (such as a customer post and an Estim option) is reported as **different scope**, by count,
and isn't used for coverage or the gap. If it has no other pair, the side that is in a total counts as only customer
or only Estim.

## Reporting

- Results are given for each of the ten runs, and as the lowest and highest across them. No run is picked, left out or
  called the best.
- The pairing decides much of the result, so the report gives what the sheet records about who paired, and how many
  sheet rows have each status.
- This measures agreement with one calculation. It doesn't prove that either side is right. Why posts are missed is
  looked at separately, after pairing.
