void prefix_sum(int a[], int n)
{
  int i;
  for (i = 1; n > i; i++)
    a[i] = a[i - 1] + a[i];

}


