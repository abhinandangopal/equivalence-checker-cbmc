void prefix_sum(int a[], int n)
{
  int i;
  for (i = 2; i < n; i++)
    a[i] = a[i] + a[i - 1];

}


