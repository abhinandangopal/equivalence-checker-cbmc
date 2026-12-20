/* C integer division truncates toward zero: average(-1, 0) == 0 */
int average(int a, int b)
{
    return (a + b) / 2;
}
