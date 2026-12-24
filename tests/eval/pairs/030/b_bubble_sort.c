void bubble_sort(int a[], int n)
{
  int i;
  int j;
  for (i = 0; n > i; i++)
  {
    for (j = 0; (n - i) > (1 + j); j++)
    {
      if (a[1 + j] < a[j])
      {
        int t = a[j];
        a[j] = a[1 + j];
        a[1 + j] = t;
      }
    }

  }

}


